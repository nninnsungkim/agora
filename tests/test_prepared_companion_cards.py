"""Exercise authored branches through the scheduler, contracts and Governor."""
import unittest

from src.coaching_jobs import CoachingJobs
from src.ede.prepared_cards import MOON_ROUTE
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import ready


class PreparedCompanionTests(unittest.TestCase):
    def set_up_route(self, *, prepare_while_speaking=False):
        engine = ready()
        engine.reference_delivery = engine.reasoner.reference_delivery = True
        engine.replacement_enabled = engine.reasoner.replacement_enabled = True
        engine.reasoner.delivery_interval_ms = 20000
        engine.reasoner.prepare_while_speaking = prepare_while_speaking
        engine.state.session_brief = MOON_ROUTE
        jobs = CoachingJobs(engine)
        self.addCleanup(jobs.close)
        engine.push(event('moon-parent', 'Our rover has two routes across the craters on the Moon.',
                          role='PARENT', start=1000))
        jobs.pump(1101)
        return engine, jobs

    def test_two_distinct_prepared_moves_are_issued_without_a_model_wait(self):
        engine, jobs = self.set_up_route()
        engine.push({**event('speed', 'I think the short route is faster.', start=1300), 'received_at_ms': 1410})
        jobs.pump(1411)
        first = engine.state.active_card
        self.assertEqual(first['prepared_investigation_id'], 'moon-route-speed')
        self.assertEqual(first['guidance_source'], 'PREPARED_SESSION')
        self.assertIsNone(jobs.future)
        self.assertEqual(jobs.cadence.deadline, 21411)
        engine.acknowledge_render(first['display_id'], 1520)
        jobs.pump(1521)
        self.assertEqual(jobs.cadence.slots[0]['status'], 'DISPLAYED')
        self.assertEqual(engine.state.display_history[0]['delivery_timing']['final_to_display_ms'], 110)

        engine.push(event('scout', "I'd send a smaller rover ahead.", start=7600))
        jobs.pump(7701)
        second = engine.state.active_card
        self.assertEqual(second['prepared_investigation_id'], 'moon-route-scout')
        self.assertIn('one photo', second['guidance']['message'])
        self.assertNotEqual(first['display_id'], second['display_id'])
        self.assertIsNone(jobs.future)

    def test_no_early_move_on_partial_uncertain_or_already_developed_speech(self):
        for child in (
            event('draft','The short route is faster.',start=1300,kind='TRANSCRIPT_PARTIAL'),
            {**event('low','The short route is faster.',start=1300),'asr_confidence': .1},
            event('unknown','The short route is faster.',role='OTHER',start=1300),
            event('progress','The short route is faster unless the craters slow us down.',start=1300),
            event('boundary','I want to stop. The short route is faster.',start=1300),
        ):
            with self.subTest(turn_id=child['turn_id']):
                engine, jobs = self.set_up_route()
                engine.push(child)
                jobs.pump(1450)
                self.assertIsNone(engine.state.active_card)

    def test_previous_lunar_words_do_not_anchor_a_new_route_question(self):
        engine, jobs = self.set_up_route()
        engine.push(event('home','Which route should we drive to the grocery store?',role='PARENT',start=1300))
        engine.push(event('speed','The short route is faster.',start=1500))
        jobs.pump(1610)
        self.assertIsNone(engine.state.active_card)

    def test_new_child_inquiry_can_use_preparation_after_leaving_an_activity(self):
        engine, jobs = self.set_up_route()
        engine.push(event('map', "I'm done drawing the map.", start=1300))
        jobs.pump(1401)
        self.assertIsNone(engine.state.active_card)
        engine.push(event('new', 'What if a rover could check the Moon route first?', start=1500))
        engine.push(event('scout', "I'd send a smaller rover ahead.", start=1800))
        jobs.pump(1910)
        card = engine.state.active_card
        self.assertEqual(card['prepared_investigation_id'], 'moon-route-scout')
        self.assertEqual(card['guidance']['evidence_turn_ids'], ['scout'])

    def test_a_parent_finishing_something_does_not_withdraw_the_child(self):
        engine, jobs = self.set_up_route()
        engine.push(event('pencil', "I'm done with the pencil.", role='PARENT', start=1300))
        engine.push(event('short', 'The short route is faster.', start=1500))
        jobs.pump(1610)
        self.assertEqual(engine.state.active_card['prepared_investigation_id'], 'moon-route-speed')

    def test_child_request_to_stop_cannot_supply_context_for_another_prepared_invitation(self):
        engine, jobs = self.set_up_route()
        engine.push(event('stop', "I want to stop talking about the Moon rover.", start=1300))
        engine.push(event('answer', 'The short route is faster.', start=1500))
        jobs.pump(1610)
        self.assertIsNone(engine.state.active_card)

    def test_correction_clears_prepared_card_and_stop_blocks_another(self):
        engine, jobs = self.set_up_route()
        turn = event('speed', 'The short route is faster.', start=1300)
        engine.push(turn)
        jobs.pump(1410)
        self.assertIsNotNone(engine.state.active_card)
        engine.push({**turn, 'text':'I am still deciding.', 'event_type':'TRANSCRIPT_CORRECTED'})
        jobs.pump(1500)
        self.assertIsNone(engine.state.active_card)
        engine.controls(child_wants_stop=True)
        engine.push(event('reserve', 'The longer route is safer.', start=8000))
        jobs.pump(8110)
        self.assertIsNone(engine.state.active_card)

    def test_partial_can_prepare_a_move_but_only_the_final_can_release_it(self):
        engine, jobs = self.set_up_route(prepare_while_speaking=True)
        speed = 'The short route is faster.'
        engine.push(event('speed', speed, start=1300, kind='TRANSCRIPT_PARTIAL'))
        jobs.prepare_from_speech(engine.state.turns['speed'], speed, 1400)
        self.assertEqual(jobs.speech_preparation['option']['id'], 'moon-route-speed')
        jobs.pump(1401)
        self.assertIsNone(engine.state.active_card)

        engine.push({**event('speed', speed, start=1300), 'received_at_ms': 1500})
        jobs.pump(1501)
        card = engine.state.active_card
        self.assertEqual(card['delivery_timing']['speech_prepared_at_ms'], 1400)
        self.assertEqual(card['delivery_timing']['final_received_at_ms'], 1500)
        self.assertEqual(card['guidance']['evidence_turn_ids'], ['speed'])
        self.assertIsNone(jobs.speech_preparation)

    def test_final_reversal_cannot_release_the_staged_move(self):
        engine, jobs = self.set_up_route(prepare_while_speaking=True)
        speed = 'The short route is faster.'
        engine.push(event('speed', speed, start=1300, kind='TRANSCRIPT_PARTIAL'))
        jobs.prepare_from_speech(engine.state.turns['speed'], speed, 1400)
        self.assertIsNotNone(jobs.speech_preparation)
        engine.push(event('speed', speed + ' Wait, it has to slow down at every crater.', start=1300))
        jobs.pump(1550)
        self.assertIsNone(engine.state.active_card)
        self.assertIsNone(jobs.speech_preparation)
