"""Customer Rehearsal/CoachingJobs path, a logical clock and authored HTTP responses."""
import json
from io import BytesIO
from threading import Event
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.presentation import automatic_set_count
from src.iphone_experiment import Rehearsal
from tests.test_guided_events import event


OWNERSHIP = 'If a neighbor fixed your bike, who would own it afterward?'
VISITORS = 'Museums can exhibit borrowed maps. Who should get to see this one if it goes home?'
ACCESS = 'Could a copy travel while the fragile original stays put?'


def card_context(title, direction):
    return dict(title=title, direction=direction, why=None,
                useful_while='The family is choosing what to do with the map.',
                retire_when='The family has tried this approach.')


class LiveStackFlowTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0
        self.requests = []
        self.drafting = Event()
        self.release = Event()
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_TEST', 'EDE_STREAM': '0'}):
            reasoner = GuidedReasoner(allow_paid_api=True, max_calls=30, enable_search=False)
        self.app = Rehearsal(reasoner=reasoner)
        for override in (patch.object(self.app, 'now', side_effect=lambda: self.clock),
                         patch('src.ede.reasoner.urlopen', side_effect=self.transport)):
            override.start()
            self.addCleanup(override.stop)
        self.sid = self.app.begin(True, 'SYNTHETIC_TEXT', 'Who gets the restored map?')['session_id']
        self.jobs = self.app.coaching_jobs
        self.addCleanup(self.jobs.close)
        self.addCleanup(self.release.set)

    def transport(self, request, **kwargs):
        packet = json.loads(json.loads(request.data)['input'])
        if 'new_turns' in packet:
            self.requests.append(('scope', packet['new_turns'][-1]['turn_id']))
            result = dict(state_version=packet['state_version'], changed_at_turn_id=None,
                          recap_turn_id=None)
            if packet['new_turns'][-1]['turn_id'] == 'p-pivot':
                result['changed_at_turn_id'] = 'p-pivot'
            if packet.get('candidate_message') == VISITORS and packet['new_turns'][-1]['turn_id'] == 'p-draft-premise':
                result['draft_premise_changed_at_turn_id'] = 'p-draft-premise'
            if 'displayed_references' in packet:
                answers = {VISITORS: 'p-access-answer', OWNERSHIP: 'p-ownership-answer'}
                result['resolved_displayed'] = [dict(display_id=card['display_id'], turn_id=answers[card['message']])
                    for card in packet['displayed_references']
                    if answers.get(card['message']) in card['answer_turn_ids']]
                result['outdated_displayed'] = [dict(display_id=card['display_id'], turn_id='p-premise')
                    for card in packet['displayed_references']
                    if card['message'] == VISITORS and 'p-premise' in card['answer_turn_ids']]
        else:
            last = packet['latest_turn_id']
            self.requests.append(('coach', last))
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            result.update(speaker_assignments=[], stack_updates=None)
            visible = {row['guidance']['message']: row['display_id'] for row in packet['guidance_stack']}
            message = {'c1': OWNERSHIP, 'c2': VISITORS, 'c4': ACCESS}.get(last)
            if message:
                result['guidance'] = dict(message=message, evidence_turn_ids=[last], confidence='HIGH')
                result['learning_update'] = dict(plan=dict(opportunity=message, intended_child_action=message,
                                                          evidence_turn_ids=[last]), review=None)
            if last in ('c-options', 'c-invalid-option'):
                result['guidance'] = dict(message=OWNERSHIP, evidence_turn_ids=[last], confidence='HIGH')
                result['card_context'] = card_context('Work out who owns it', 'CHECK')
                result['learning_update'] = dict(plan=dict(opportunity='Distinguish repair from owning',
                    intended_child_action='Name who owns the bicycle after a repair', evidence_turn_ids=[last]), review=None)
                result['alternative_directions'] = [
                    dict(guidance=dict(message=VISITORS,
                            evidence_turn_ids=[last if last == 'c-options' else 'made-up-turn'],
                            confidence='HIGH', reported_words=None),
                         card_context=card_context('Consider the visitors', 'FOLLOW'),
                         intended_child_action='Choose who should be able to visit the map',
                         safeguards=dict(knowledge_source_ids=[], requires_verified_knowledge=False,
                                         context_source_ids=[])),
                    dict(guidance=dict(message=ACCESS, evidence_turn_ids=[last],
                            confidence='HIGH', reported_words=None),
                         card_context=card_context('Try a traveling copy', 'CHANGE'),
                         intended_child_action='Design a way to share the map without moving the original',
                         safeguards=dict(knowledge_source_ids=[], requires_verified_knowledge=False,
                                         context_source_ids=[]))]
            if last == 'c2':
                self.drafting.set()
                if not self.release.wait(timeout=5):
                    raise AssertionError('The parent follow-up was never fed to the live worker.')
            if last in ('c3', 'c4'):
                source = OWNERSHIP if last == 'c3' else VISITORS
                result['stack_updates'] = [dict(display_id=visible[source],
                    action='ADDRESSED' if last == 'c3' else 'REFINE', evidence_turn_ids=[last])]
            if last == 'done-with-bike':
                result['safeguards']['participation_boundary_turn_ids'] = [last]
                result['stack_updates'] = [dict(display_id=visible[OWNERSHIP],
                    action='OUTDATED', evidence_turn_ids=[last])]
            if last == 'p-asked' and OWNERSHIP in visible:
                result['stack_updates'] = [dict(display_id=visible[OWNERSHIP],
                    action='PARENT_ASKED', evidence_turn_ids=[last])]
            if last == 'c-reply':
                followup = packet['learning_followup_work']
                result['learning_update'] = dict(plan=None, review=dict(
                    opportunity_id=followup['opportunity_id'], parent_use_turn_ids=['p-asked'],
                    child_response_turn_ids=[last], observation='The parent asked about repair; '
                        'the child distinguished repairing the object from owning it.'))
        response = BytesIO(json.dumps(dict(status='completed', usage={}, output=[dict(content=[
            dict(type='output_text', text=json.dumps(result))])])).encode())
        response.headers = {'Content-Type': 'application/json'}
        return response

    def say(self, at, tid, role, words):
        self.clock = at
        self.app.ingest(self.sid, event(self.sid, event_id=tid, event_type='TRANSCRIPT_FINAL',
            turn_id=tid, speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT',
            start_ms=at-500, end_ms=at, text=words, speaker_confidence=1), include_diagnostics=False)

    def view(self, at):
        self.clock = at
        # Drain already dispatched work at the actual client poll time. Real thread
        # completion, not a sleep or a mock commit, establishes the ordering.
        for _ in range(12):
            response = self.app.view(self.sid, include_turns=True, include_diagnostics=False)
            future = self.jobs.future or (self.jobs.scope_probe or {}).get('future')
            if not future:
                return response['guidance_stack']
            future.result(timeout=5)
        self.fail('Coaching continued dispatching without new evidence.')

    def ack(self, card):
        did = card['display_id']
        result = self.app.view(self.sid, verify_display_id=did, include_diagnostics=False)
        self.assertEqual(result.get('verified_display_id'), did)
        self.assertTrue(self.app.acknowledge_render(self.sid, did, 'BROWSER')['acknowledged'])

    def assert_point_messages(self, cards, expected):
        self.assertEqual([card['guidance']['message'] for card in cards], expected)

    def start_group(self, turn='c-options'):
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, turn, 'CHILD', 'They fixed it, so they could keep it. But then what about the visitors?')
        return self.view(3000)

    def test_hidden_parent_returns_after_lease_and_only_rendered_cards_count(self):
        self.app.view(self.sid, browser_hidden=True, visibility_time_ms=100)
        cards = self.start_group()
        ids = [card['display_id'] for card in cards]
        self.assertEqual([c['delivery_status'] for c in cards], ['BUFFERED'] * 3)
        self.assertEqual(self.view(35000)[0]['rendered_at_ms'], None)
        with self.assertRaises(ValueError):
            self.app.acknowledge_render(self.sid, ids[0], 'BROWSER')
        self.app.view(self.sid, browser_hidden=False, visibility_time_ms=102)
        self.app.view(self.sid, browser_hidden=True, visibility_time_ms=101)
        claimed = self.app.view(self.sid, browser_hidden=False, visibility_time_ms=102,
                                verify_display_ids=ids[:2])
        self.assertEqual(claimed['verified_display_ids'], ids[:2])
        self.assertEqual([r['delivery_status'] for r in claimed['guidance_stack']], ['ISSUED','ISSUED','BUFFERED'])
        self.app.acknowledge_render(self.sid, ids[0], 'BROWSER')
        pending = self.view(45000)
        self.assertEqual([row['delivery_status'] for row in pending], ['RENDER_CONFIRMED','BUFFERED','BUFFERED'])
        self.assertEqual(automatic_set_count(self.app.engine.state.display_history,self.clock), 1)

    def test_suspended_paint_without_a_hidden_event_recovers_after_foreground_refresh(self):
        self.app.view(self.sid, browser_hidden=False, visibility_time_ms=100)
        ids = [row['display_id'] for row in self.start_group()]
        rows = self.view(24000)
        self.assertEqual([r['buffer_reason'] for r in rows], ['NO_PAINT_ACK'] * 3)
        self.assertTrue(all(r['rendered_at_ms'] is None for r in rows))
        value = self.app.view(self.sid, browser_hidden=False, visibility_time_ms=100, verify_display_ids=ids)
        self.assertEqual(value['verified_display_ids'], ids)

    def test_hidden_answer_and_topic_change_do_not_reappear_on_return(self):
        cards = self.start_group()
        ids = [card['display_id'] for card in cards]
        self.app.view(self.sid, browser_hidden=True, visibility_time_ms=100)
        self.say(17500, 'p-access-answer', 'PARENT',
                 'Both museums agreed to let any visitor see the map. Everyone can still get to it.')
        remaining = self.view(17650)
        self.assertEqual([card['display_id'] for card in remaining], [ids[0], ids[2]])
        result = self.app.view(self.sid, browser_hidden=False, visibility_time_ms=102, verify_display_ids=ids)
        self.assertEqual(result['verified_display_ids'], [ids[0],ids[2]])
        self.app.view(self.sid, browser_hidden=True, visibility_time_ms=103)
        self.say(39000, 'p-pivot', 'PARENT', 'Now let us leave the map and talk about how to feed the horses.')
        self.view(39500)
        latest = self.app.view(self.sid, browser_hidden=False, visibility_time_ms=104, verify_display_ids=ids)
        self.assertFalse(set(ids) & set(latest.get('verified_display_ids', [])))
        self.assertTrue(all(row['rendered_at_ms'] is None for row in self.app.engine.state.display_history))

    def test_background_capture_can_accumulate_distinct_issuances_without_an_ack(self):
        self.app.view(self.sid, browser_hidden=True, visibility_time_ms=100)
        self.release.set()
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'The museum fixed it.')
        first = self.view(3000)
        self.assert_point_messages(first, [OWNERSHIP])
        self.say(10000, 'c2', 'CHILD', 'What about the people who wanted to see it?')
        self.assert_point_messages(self.view(10500), [OWNERSHIP, VISITORS])
        self.say(25000, 'c3', 'CHILD', 'You still own your bike if a neighbor fixes it.')
        valid = self.view(30000)
        self.assert_point_messages(valid, [VISITORS])
        did = valid[0]['display_id']
        result = self.app.view(self.sid, browser_hidden=False, visibility_time_ms=102, verify_display_ids=[did])
        self.assertEqual(result['verified_display_ids'], [did])
        self.assertTrue(self.app.acknowledge_render(self.sid, did, 'BROWSER')['acknowledged'])
        self.assertEqual([(r['rendered_at_ms'],r['retirement_reason'] if 'retirement_reason' in r else None)
                          for r in self.app.engine.state.display_history], [(None,'ADDRESSED'),(30000,None)])

    def test_one_request_and_exposure_set_can_issue_independent_directions(self):
        cards = self.start_group()
        self.assert_point_messages(cards, [OWNERSHIP, VISITORS, ACCESS])
        ids = [card['display_id'] for card in cards]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual({card['automatic_set_id'] for card in cards}, {ids[0]})
        verified = self.app.view(self.sid, verify_display_id=ids[0], include_diagnostics=False)
        self.assertEqual(verified['verified_display_ids'], ids)
        for card in cards:
            self.ack(card)
        state = self.app.engine.state
        self.assertEqual(automatic_set_count(state.display_history, self.clock), 1)
        self.assertEqual(state.active_card['display_id'], ids[0])
        self.assertEqual({work['display_id'] for work in state.learning_history}, set(ids))
        self.assertTrue(all(not work['reviews'] for work in state.learning_history))
        self.assertEqual(self.requests, [('coach', 'c-options')])

        self.say(17500, 'p-access-answer', 'PARENT',
                 'Both museums agreed to let any visitor see the map. Everyone can still get to it.')
        remaining = self.view(17650)
        self.assertEqual([card['display_id'] for card in remaining], [ids[0], ids[2]])
        self.assertEqual(len(state.display_history), 3)
        self.assertEqual(state.presentation_events[-1]['display_id'], ids[1])
        self.assertEqual(state.presentation_events[-1]['reason'], 'ANSWERED')
        self.assertEqual(self.requests, [('coach', 'c-options'), ('coach', 'p-access-answer'),
                                        ('scope', 'p-access-answer')])

    def test_unreliable_direction_does_not_drop_the_other_points(self):
        cards = self.start_group('c-invalid-option')
        self.assert_point_messages(cards, [OWNERSHIP, ACCESS])
        self.assertEqual(self.requests, [('coach', 'c-invalid-option')])

    def test_possible_change_before_first_paint_retires_only_unpainted_alternatives(self):
        cards = self.start_group()
        self.ack(cards[0])
        self.ack(cards[1])
        self.say(3500, 'p-continuing', 'PARENT', "Actually, the map belongs to a family in Ohio.")
        remaining = self.view(3600)
        self.assert_point_messages(remaining, [OWNERSHIP, VISITORS])
        self.assertEqual([card['display_id'] for card in remaining], [card['display_id'] for card in cards[:2]])
        with self.assertRaises(ValueError):
            self.app.acknowledge_render(self.sid, cards[2]['display_id'], 'BROWSER')
        self.assertEqual(self.app.engine.state.display_history[-1]['retirement_reason'],
                         'UNCONFIRMED_ALTERNATIVE_BEFORE_FIRST_PAINT')

    def test_acknowledgment_before_first_paint_keeps_all_directions(self):
        cards = self.start_group()
        self.ack(cards[0])
        self.say(3500, 'p-quick-ack', 'PARENT', 'Okay.')
        remaining = self.view(3600)
        self.assertEqual([card['display_id'] for card in remaining], [card['display_id'] for card in cards])
        self.ack(cards[1])
        self.ack(cards[2])

    def test_parent_asks_then_child_replies_after_the_question_has_left_the_screen(self):
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'They fixed it. I think they can keep it.')
        first = self.view(3000)
        self.ack(first[0])
        self.say(18000, 'p-asked', 'PARENT', 'If I fix your bike, whose bike is it?')
        self.assertEqual(self.view(21800), [])
        state = self.app.engine.state
        self.assertEqual(state.presentation_events[-1]['reason'], 'PARENT_ASKED')
        self.assertEqual(state.learning_history[0]['reviews'], [])
        self.say(28000, 'c-reply', 'CHILD', 'Mine! You fixed it but you did not buy it.')
        self.assertEqual(self.view(28300), [])
        review, = state.learning_history[0]['reviews']
        self.assertEqual(review['parent_use_turn_ids'], ['p-asked'])
        self.assertEqual(review['child_response_turn_ids'], ['c-reply'])
        self.assertEqual(review['causal_effect'], 'NOT_ESTABLISHED')

    def test_finishing_one_activity_keeps_the_other_question_and_live_session(self):
        self.say(1000, 'p1', 'PARENT', 'Should the museum give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'They fixed it, so maybe they own it now.')
        first, = self.view(3000)
        self.ack(first)
        self.release.set()
        self.say(10000, 'c2', 'CHILD', 'But if it goes home, what about the people who want to see it?')
        both = self.view(11300)
        self.assert_point_messages(both, [OWNERSHIP, VISITORS])
        self.ack(both[1])
        self.say(25000, 'done-with-bike', 'CHILD', "I'm done pretending about the bike. I still care about the visitors.")
        kept, = self.view(25300)
        self.assertEqual(kept['guidance']['message'], VISITORS)
        self.assertEqual(kept['display_id'], both[1]['display_id'])
        self.assertEqual(kept['stack_position'], both[1]['stack_position'])
        self.assertEqual(len(self.app.engine.state.display_history), 2)
        self.assertEqual(self.app.phase, 'live')
        self.assertFalse(self.app.engine.state.controls['child_wants_stop'])
        self.assertFalse(self.app.engine.state.controls['paused'])
        self.say(32000, 'c4', 'CHILD', 'I heard the old paper can break if you roll it up.')
        next_card, = self.view(32300)
        self.assertEqual(next_card['guidance']['message'], ACCESS)
        self.assertEqual(next_card['stack_id'], both[1]['stack_id'])
        self.assertEqual(self.app.control(self.sid, 'end'), {'ended': True})
        self.assertEqual(self.app.phase, 'ended')

    def test_multiple_points_follow_a_continuing_conversation(self):
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'They fixed it. I think they can keep it.')
        first = self.view(3000)
        self.assert_point_messages(first, [OWNERSHIP])
        self.ack(first[0])

        self.say(10000, 'c2', 'CHILD', 'What about the people who wanted to see it?')
        self.assertTrue(self.drafting.wait(timeout=5))
        self.say(11000, 'p2', 'PARENT', 'People here would really miss it.')
        self.release.set()
        two = self.view(11300)
        self.assert_point_messages(two, [OWNERSHIP, VISITORS])
        self.ack(two[1])
        two_ids = [card['stack_id'] for card in two]

        self.say(18000, 'c2b', 'CHILD', 'My friend would go just to see the sea monster.')
        follow_up = self.view(18300)
        self.assertEqual([card['stack_id'] for card in follow_up], two_ids)
        self.assert_point_messages(follow_up, [OWNERSHIP, VISITORS])

        self.say(25000, 'c3', 'CHILD', 'You would still own your bike. Fixing it does not make it theirs.')
        remaining = self.view(25300)
        self.assert_point_messages(remaining, [VISITORS])
        self.assertEqual(remaining[0]['display_id'], two[1]['display_id'])

        self.say(32000, 'c4', 'CHILD', 'Wait, they said the paper breaks if you roll it up.')
        updated = self.view(32300)
        self.assert_point_messages(updated, [ACCESS])
        self.assertEqual(updated[0]['stack_id'], two_ids[1])
        self.assertEqual(updated[0]['previous_wording']['display_id'], two[1]['display_id'])
        self.ack(updated[0])
        committed = self.view(32500)
        self.assertNotIn('previous_wording', committed[0])
        self.assert_point_messages(committed, [ACCESS])

        rows = self.app.engine.state.display_history
        self.assertEqual([(row['issued_at_ms'], row['rendered_at_ms'], row.get('retired_at_ms'),
                           row.get('retirement_reason')) for row in rows],
                         [(3000, 3000, 25300, 'ADDRESSED'), (11300, 11300, 32300, 'REFINED'),
                          (32300, 32300, None, None)])
        self.assertFalse(any(row.get('error') for row in self.app.engine.state.decisions))
        self.assertEqual([turn for task, turn in self.requests if task == 'coach'],
                         ['c1', 'c2', 'c2b', 'c3', 'c4'])
        self.assertEqual([turn for task, turn in self.requests if task == 'scope'], ['p2', 'c2b'])

    def start_two_points(self):
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'They fixed it. I think they can keep it.')
        first = self.view(3000)
        self.ack(first[0])
        self.say(10000, 'c2', 'CHILD', 'What about the people who wanted to see it?')
        self.assertTrue(self.drafting.wait(timeout=5))
        self.release.set()
        two = self.view(11300)
        self.assert_point_messages(two, [OWNERSHIP, VISITORS])
        self.ack(two[1])
        return two

    def spend_first_scope_check(self):
        ids = [card['display_id'] for card in self.start_two_points()]
        self.say(13000, 'p-first', 'PARENT', 'What about the person who repaired it?')
        self.assertEqual([card['display_id'] for card in self.view(13100)], ids)
        self.assertEqual([turn for task, turn in self.requests if task == 'scope'], ['p-first'])
        return ids

    def test_announced_topic_can_retire_visible_cards_within_the_same_slot(self):
        self.spend_first_scope_check()
        self.say(14300, 'p-ordinary', 'PARENT', 'Who was supposed to fix the torn paper?')
        self.view(14400)
        self.say(15500, 'p-pivot', 'PARENT', 'New question. Are we having pasta tonight?')
        self.assertEqual(self.view(15600), [])
        self.assertEqual(self.app.engine.discussion_boundary['turn_id'], 'p-pivot')
        self.assertEqual(self.requests, [('coach', 'c1'), ('coach', 'c2'),
                                        ('scope', 'p-first'), ('scope', 'p-pivot')])
        self.assertEqual([c['status'] for c in self.jobs.cadence.slot['scope_checks']], ['SAME', 'CHANGED'])

    def test_announced_followup_keeps_cards_and_is_not_checked_again(self):
        ids = self.spend_first_scope_check()
        self.say(14300, 'p-related', 'PARENT', 'New question. Who should pay for fixing the map?')
        self.assertEqual([card['display_id'] for card in self.view(14400)], ids)
        self.view(14500)
        self.say(15500, 'p-follow', 'PARENT', 'Does that depend on how expensive it is?')
        self.assertEqual([card['display_id'] for card in self.view(15600)], ids)
        self.assertEqual(self.requests, [('coach', 'c1'), ('coach', 'c2'),
                                        ('scope', 'p-first'), ('scope', 'p-related')])
        self.assertIsNone(self.app.engine.discussion_boundary)

    def test_existing_scope_retires_newest_answered_card_without_a_successor(self):
        two = self.start_two_points()
        self.say(14000, 'p-access-question', 'PARENT', 'Why?')
        self.assert_point_messages(self.view(14100), [OWNERSHIP, VISITORS])
        self.say(17500, 'p-access-answer', 'PARENT',
                 'Both museums agreed to let any visitor see the map. Everyone can still get to it.')
        remaining = self.view(17650)
        self.assert_point_messages(remaining, [OWNERSHIP])
        self.assertEqual(remaining[0]['display_id'], two[0]['display_id'])
        self.assertEqual(self.jobs._scope_packet(None)['displayed_reference_id'], two[0]['display_id'])
        state = self.app.engine.state
        self.assertEqual(state.presentation_events[-1]['reason'], 'ANSWERED')
        self.assertEqual(state.presentation_events[-1]['evidence_turn_ids'], ['p-access-answer'])
        self.assertEqual(len(state.display_history), 2)
        self.assertEqual([turn for task, turn in self.requests if task == 'coach'], ['c1', 'c2'])

    def test_existing_scope_retires_older_answered_card_without_a_successor(self):
        two = self.start_two_points()
        self.say(14000, 'p-access-question', 'PARENT', 'Why?')
        self.assert_point_messages(self.view(14100), [OWNERSHIP, VISITORS])
        self.say(17500, 'p-ownership-answer', 'PARENT',
                 'It is still your bike. Fixing it would not make it the neighbor’s bike.')
        remaining = self.view(17650)
        self.assert_point_messages(remaining, [VISITORS])
        self.assertEqual(remaining[0]['display_id'], two[1]['display_id'])
        state = self.app.engine.state
        self.assertEqual(state.presentation_events[-1]['reason'], 'ANSWERED')
        self.assertEqual(state.presentation_events[-1]['display_id'], two[0]['display_id'])
        self.assertEqual(state.presentation_events[-1]['evidence_turn_ids'], ['p-ownership-answer'])
        checks = [c for s in self.jobs.cadence.slots for c in s.get('scope_checks', ())]
        self.assertEqual(checks[-1]['applied_retirements'], 1)
        self.assertEqual(self.requests, [('coach', 'c1'), ('coach', 'c2'), ('scope', 'p-ownership-answer')])

    def test_explanation_preserves_pending_and_displayed_cards_then_a_pivot_clears_without_generation(self):
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'They fixed it. I think they can keep it.')
        self.ack(self.view(3000)[0])
        self.say(10000, 'c2', 'CHILD', 'The sea monster is peeling. Its paint looks loose.')
        self.assertTrue(self.drafting.wait(timeout=5))
        self.say(11000, 'p2', 'PARENT', 'And the monster is peeling because the paint is old.')
        self.release.set()
        two = self.view(11300)
        self.assert_point_messages(two, [OWNERSHIP, VISITORS])
        self.ack(two[1])
        self.assertEqual(two[1]['delivery_timing']['scope']['status'], 'SKIPPED_CONTINUATION')
        self.assertEqual(self.requests, [('coach', 'c1'), ('coach', 'c2')])

        self.say(14000, 'p-okay', 'PARENT', 'Okay.')
        self.assertEqual([card['display_id'] for card in self.view(14100)], [card['display_id'] for card in two])
        self.assertEqual(self.requests, [('coach', 'c1'), ('coach', 'c2')])

        self.say(17500, 'p-pivot', 'PARENT', 'Would the sea monster be able to breathe underwater?')
        self.assertEqual(self.view(17650), [])
        self.assertEqual(self.requests, [('coach', 'c1'), ('coach', 'c2'), ('scope', 'p-pivot')])
        self.assertEqual(self.app.engine.discussion_boundary['turn_id'], 'p-pivot')
        checks = [c for s in self.jobs.cadence.slots for c in s.get('scope_checks', ())]
        self.assertTrue(checks[-1]['applied_boundary'])

    def test_brief_aside_preserves_pending_draft_and_task_transition_clears_without_a_new_card(self):
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'They fixed it. I think they can keep it.')
        self.ack(self.view(3000)[0])
        self.say(10000, 'c2', 'CHILD', 'What about the people who want to see it?')
        self.assertTrue(self.drafting.wait(timeout=5))
        self.say(11000, 'p-aside', 'PARENT', "Yes. Who's going to teach you?")
        self.release.set()
        two = self.view(11300)
        self.assert_point_messages(two, [OWNERSHIP, VISITORS])
        self.ack(two[1])
        self.assertEqual(two[1]['delivery_timing']['scope']['status'], 'SKIPPED_CONTINUATION')
        self.assertEqual(self.requests, [('coach', 'c1'), ('coach', 'c2')])

        self.say(15000, 'p-rehearse', 'PARENT', "Okay? Now, we're going to go to the role play.")
        boundary = self.app.engine.discussion_boundary
        self.assertEqual((boundary['turn_id'], boundary['kind'], boundary['confirmed_at_ms']),
                         ('p-rehearse', 'EXPLICIT_TASK_CHANGE', 15000))
        self.assertEqual(self.view(15001), [])
        clear_events = [event for event in self.app.engine.state.presentation_events if event['action'] == 'CLEAR']
        self.assertEqual([(event['display_id'],event['reason'],event['at_ms']) for event in clear_events],
                         [(card['display_id'],'DISCUSSION_CHANGED',15000) for card in two])
        self.assertFalse(any(task == 'scope' for task,_ in self.requests))

    def test_changed_premise_retires_one_point_without_closing_the_inquiry(self):
        two = self.start_two_points()
        self.say(17500, 'p-premise', 'PARENT', 'Actually the archive sealed the original. No visitors can see it there.')
        surviving, = self.view(17650)
        self.assertEqual(surviving['display_id'], two[0]['display_id'])
        self.assertIsNone(self.app.engine.discussion_boundary)
        event = self.app.engine.state.presentation_events[-1]
        self.assertEqual((event['reason'], event['display_id'], event['evidence_turn_ids']),
                         ('PREMISE_CHANGED', two[1]['display_id'], ['p-premise']))

    def test_changed_premise_blocks_pending_point_and_keeps_the_existing_inquiry(self):
        self.say(1000, 'p1', 'PARENT', 'Should we give the old map back?')
        self.say(2800, 'c1', 'CHILD', 'They fixed it. I think they can keep it.')
        first, = self.view(3000)
        self.ack(first)
        self.say(10000, 'c2', 'CHILD', 'What about the people who wanted to see it?')
        self.assertTrue(self.drafting.wait(timeout=5))
        self.say(11000, 'p-draft-premise', 'PARENT', 'Actually the archive sealed the original for good.')
        self.release.set()
        surviving, = self.view(11300)
        self.assertEqual(surviving['display_id'], first['display_id'])
        self.assertIsNone(self.app.engine.discussion_boundary)
        replacement = self.jobs.cadence.slot['superseded_draft']
        self.assertEqual((replacement['turn_id'], replacement['kind']),
                         ('p-draft-premise', 'DRAFT_PREMISE_CHANGED'))
