"""Two saved branches, the ordinary Engine/Reasoner, and an offline provider transport."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.inquiry_routes import visible_routes
from src.ede.state import ConversationState
from src.live_coach_context import workspace_context
from tests.test_coaching_preparation import event


ROUTES = [
    dict(id='route-q', kind='QUESTION', opening='What else could make the tracks?',
         when='If your child invents another explanation', next='Which clue could tell the stories apart?',
         skip_when='Both explanations have been tested.'),
    dict(id='route-a', kind='ACTION', opening='Try making one trail two different ways.',
         when='If the two trails look alike', next='Change one clue and see if I can tell.',
         skip_when='The child puts the trail away.'),
]


class LiveInquiryRouteTests(unittest.TestCase):
    def setUp(self):
        self.s = ConversationState('two-routes', session_brief=dict(inquiry_routes=deepcopy(ROUTES),
            plan_preferences=dict(coaching_weights=dict(creativity=70, persistence=30,
                                                        critical_thinking=0, curiosity=0))))
        self.s.set_controls(consent_active=True, context_consent_active=True)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_TEST'}):
            coach = GuidedReasoner(allow_paid_api=True, enable_search=False)
        self.engine = Engine(self.s, coach, stack_enabled=True)
        self.addCleanup(self.engine.close)
        self.says = 0
        self.packets = []
        self.edits = []
        self.boundary = []
        self.suggested = None
        def request(packet, **options):
            self.packets.append(deepcopy(packet))
            self.assertEqual(options['task'], 'COACHING')
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            result['safeguards']['participation_boundary_turn_ids'] = self.boundary
            if self.suggested:
                result.update(self.suggested)
            return dict(result, speaker_assignments=[], stack_updates=self.edits)
        stub = patch.object(coach.provider, 'request', side_effect=request)
        stub.start()
        self.addCleanup(stub.stop)

    def say(self, tid, text, *, role='CHILD', kind='TRANSCRIPT_FINAL', **extra):
        self.says += 1
        self.engine.push(dict(event(tid, text, role=role, kind=kind, start=self.says*1000), **extra))

    def draft(self, *edits):
        self.edits = list(edits)
        snap = self.s.snapshot(self.says*1000+110)
        snap['delivery_policy'] = {'cadence_is_target': True}
        return self.engine.prepare_snapshot(snap)

    def send(self, *edits):
        candidate = self.draft(*edits)
        self.assertIsNone(candidate['error'], candidate['validation_error'])
        return self.engine.commit(candidate, self.says*1000+120)

    def test_planned_ledger_wait_has_no_selected_investigation(self):
        self.say('c1', 'Maybe they walked here on different days.')
        snap = self.s.snapshot(1200)
        snap.update(live_ledger=True, delivery_policy={'cadence_is_target': True})

        def ledger(packet, *, task, **options):
            self.assertEqual(task, 'LIVE_LEDGER')
            self.assertTrue(packet['inquiry_routes'])
            self.assertIn('prepared_investigation_id', options['output_schema']['required'])
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            return {**result, 'speaker_assignments': [], 'stack_updates': None}

        with patch.object(self.engine.reasoner.provider, 'request', side_effect=ledger):
            candidate = self.engine.prepare_snapshot(snap)
        self.assertIsNone(candidate['error'], candidate['validation_error'])
        self.assertIsNone(candidate['reasoning']['guidance'])
        self.assertIsNone(self.engine.reasoner.prepared_investigation_id)

    def test_prepared_openers_follow_child_in_one_call_and_do_not_count_as_cards(self):
        self.assertEqual([r['current'] for r in visible_routes(self.s)], [r['opening'] for r in ROUTES])
        self.assertEqual(self.packets, [])
        self.say('p1', 'What else might have walked here?', role='PARENT')
        self.send(dict(display_id='route-q:opening', action='PARENT_ASKED', evidence_turn_ids=['p1']))
        self.assertIsNone(visible_routes(self.s)[0]['current'])
        self.assertEqual(visible_routes(self.s)[0]['next'], ROUTES[0]['next'])
        self.say('c1', 'What if the two dinosaurs walked here at different times?')
        res = self.send(dict(display_id='route-q:waiting', action='ADVANCE', evidence_turn_ids=['c1']))
        self.assertEqual(res['decision'], 'WAIT')
        self.assertEqual(res['route_updates'][0]['evidence_turn_ids'], ['c1'])
        routes = visible_routes(self.s)
        self.assertEqual([r['current'] for r in routes], [ROUTES[0]['next'], ROUTES[1]['opening']])
        self.assertEqual(len(self.packets), 2)
        self.assertEqual(self.packets[1]['inquiry_routes'][0]['step_id'], 'route-q:waiting')
        self.assertEqual(self.packets[1]['session_brief']['plan_preferences']['coaching_weights']['creativity'], 70)
        self.assertNotIn('inquiry_routes', self.packets[1]['session_brief'])
        self.assertEqual(self.s.display_history, [])
        self.assertEqual(self.s.learning_history, [])
        self.say('c2', 'I put the clay back. I still want to know who walked first.')
        self.boundary = ['c2']
        self.send(dict(display_id='route-a:opening', action='OUTDATED', evidence_turn_ids=['c2']))
        self.assertEqual([r['id'] for r in visible_routes(self.s)], ['route-q'])
        self.assertFalse(self.engine.closed)
        self.assertFalse(self.s.controls['child_wants_stop'])

    def test_guards_and_corrections_are_specific_to_one_branch(self):
        self.say('x', 'Maybe a bird?', role='OTHER')
        self.say('p', 'Like a bird?', role='PARENT')
        self.say('l', 'Not clear.', asr_confidence=.1)
        self.say('c', 'It might be a big bird.')
        bad = lambda tid: dict(display_id='route-q:opening', action='ADVANCE', evidence_turn_ids=[tid])
        for tid in ('x', 'p', 'l', 'missing'):
            self.assertNotIn('route_updates', self.send(bad(tid)))
        self.assertNotIn('route_updates', self.send(bad('c'), bad('c')))
        self.send(bad('c'))
        self.say('a', 'Enough with the clay. I want to draw instead.')
        self.send(dict(display_id='route-a:opening', action='OUTDATED', evidence_turn_ids=['a']))
        self.say('c', 'No, I have no idea what made it.', kind='TRANSCRIPT_CORRECTED')
        self.assertEqual([r['step_id'] for r in visible_routes(self.s)], ['route-q:opening'])
        self.say('a', 'Deleted.', kind='TRANSCRIPT_RETRACTED')
        self.assertEqual([r['step_id'] for r in visible_routes(self.s)], ['route-q:opening','route-a:opening'])

    def test_topic_change_and_withdrawal_cannot_surface_a_late_route(self):
        self.say('c', 'Perhaps it was a bird.')
        candidate = self.draft(dict(display_id='route-q:opening', action='ADVANCE', evidence_turn_ids=['c']))
        self.say('p', 'Different question. Why is the moon bright?', role='PARENT')
        self.assertIsNotNone(self.engine.discussion_boundary)
        self.assertEqual(visible_routes(self.s), [])
        self.engine.commit(candidate, self.says*1000+200)
        self.assertEqual(visible_routes(self.s), [])
        self.assertFalse(self.engine.closed)
        self.say('p', 'Maybe the footprints came from a bird?', role='PARENT', kind='TRANSCRIPT_CORRECTED')
        self.assertTrue(visible_routes(self.s))
        self.engine.controls(paused=True)
        self.assertEqual(visible_routes(self.s), [])
        self.engine.controls(paused=False, context_consent_active=False)
        self.assertEqual(visible_routes(self.s), [])

    def test_source_and_route_projection_stay_scoped_during_resume_and_transcription_only(self):
        self.s.session_brief['title'] = 'Why does the Moon change shape?'
        start = workspace_context(self.engine, [], 0)
        self.assertEqual(len(start['inquiry_routes']), 2)
        self.assertEqual(start['plan_facts'][0]['publisher'], 'NASA')
        self.say('c', 'I can draw the bright side.')
        self.say('p', 'Different question. Who can vote?', role='PARENT')
        # The family checkpoint serializes dataclass fields and reconstructs an Engine.
        restored = Engine(deepcopy(self.s), self.engine.reasoner, stack_enabled=True)
        self.addCleanup(restored.close)
        self.assertEqual(restored.discussion_boundary['turn_id'], 'p')
        projected = workspace_context(restored, [], 4000)
        self.assertEqual(projected['inquiry_routes'], [])
        self.assertNotIn('plan_facts', projected)
        self.engine.controls(context_consent_active=False)
        self.assertEqual(workspace_context(self.engine, [], 4000)['inquiry_routes'], [])
        self.assertNotIn('plan_facts', workspace_context(self.engine, [], 4000))
        self.s.discussion_boundary = None
        self.engine.controls(context_consent_active=True)
        self.s.stack_enabled = False
        self.assertNotIn('inquiry_routes', workspace_context(self.engine, [], 4000))
        self.engine.reasoner.attribution_only = True
        self.assertEqual(workspace_context(self.engine, [], 4000)['inquiry_routes'], [])
        self.assertNotIn('plan_facts', workspace_context(self.engine, [], 4000))

    def test_linked_card_removed_on_progress_but_unrelated_branch_remains(self):
        self.say('c1', 'I wonder if two walks would look like one.')
        self.suggested = dict(prepared_investigation_id='route-a:opening',
            guidance=dict(message='Make one trail in two trips. Can I spot where you stopped?',
                          confidence='HIGH', evidence_turn_ids=['c1']),
            learning_update=dict(plan=dict(opportunity='Distinguish the number of trips.',
                intended_child_action='Make and compare trails.', evidence_turn_ids=['c1']), review=None))
        result = self.send()
        self.assertEqual(result['decision'], 'SHOW')
        row = self.engine.presentation(1130)['guidance_stack'][0]
        self.assertEqual((row['route_id'], row['route_kind']), ('route-a', 'ACTION'))
        self.engine.acknowledge_render(row['display_id'], 1140)
        self.suggested = None
        self.say('c2', 'These two trails look the same to me.')
        self.send(dict(display_id='route-a:opening', action='ADVANCE', evidence_turn_ids=['c2']))
        self.assertEqual(self.engine.presentation(2140)['guidance_stack'], [])
        self.assertEqual([r['step_id'] for r in visible_routes(self.s)], ['route-q:opening','route-a:next'])
        self.assertEqual(self.s.display_history[0]['retirement_reason'], 'PREPARED_STEP_COMPLETED')

    def test_verbatim_plan_prompt_is_not_counted_as_a_new_coaching_card(self):
        self.say('c1', 'I wonder what else could have made it.')
        self.suggested = dict(guidance=dict(message=ROUTES[0]['opening'], confidence='HIGH',
            evidence_turn_ids=['c1']), learning_update=dict(plan=dict(opportunity='Look for another track maker.',
            intended_child_action='Invent another explanation.', evidence_turn_ids=['c1']), review=None))
        result = self.send()
        self.assertEqual(result['reason_codes'], ['PREPARED_WORDING_ALREADY_VISIBLE'])
        self.assertEqual(self.s.display_history, [])

    def test_background_follows_grounded_question_even_after_pivot_without_a_card(self):
        self.s.session_brief['title'] = 'Why does the Moon change shape?'
        def articles():
            return workspace_context(self.engine, [], self.says*1000+200).get('plan_facts', [])
        self.assertEqual([r['id'] for r in articles()], ['lunar-phases'])
        self.say('c', 'Different question. Enough about moon phases, why is there no lunar eclipse each month?')
        self.engine.confirm_discussion_change('c', 1100)
        self.assertEqual([(r['id'], r['evidence_turn_ids'], r['publisher']) for r in articles()],
                         [('lunar-eclipses', ['c'], 'NASA')])
        self.say('p', 'Why?', role='PARENT')
        self.assertEqual(articles()[0]['id'], 'lunar-eclipses')
        self.say('m', 'What is the area of a rectangle?', kind='TRANSCRIPT_PARTIAL')
        self.assertEqual(articles()[0]['id'], 'lunar-eclipses')
        self.say('m', 'What is the area of a rectangle?', role='OTHER')
        self.assertEqual(articles()[0]['id'], 'lunar-eclipses')
        self.say('n', 'Can we talk about voting at school?')
        self.assertEqual(articles(), [])
        self.assertEqual(self.s.display_history, [])
        self.assertFalse(self.engine.closed)
        self.assertEqual(self.packets, [])
