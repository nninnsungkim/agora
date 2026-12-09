"""Controlled concurrent provider completions through the production Guided coach."""
from threading import Event, Lock
import unittest
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event


OLD = 'Where would you put a second fold to test why the paper sagged?'
FRESH = 'If the queue emptied but lunch still ended early, what else would you time?'
THIRD = 'Would a map with accurate roads still help if it left out steep hills?'
PIVOT = 'Different question. Why does the lunch line leave us so little time to eat?'


class GatedProvider:
    """One explicit release per paid-call stand-in, independent of wall-clock timing."""
    prompt = 'Authored test responses.'
    max_output_tokens = 2000

    def __init__(self):
        self.entered = [Event() for _ in range(3)]
        self.release = [Event() for _ in range(3)]
        self.lock = Lock()
        self.inputs = []
        self.active = self.peak = 0

    def request(self, packet, *, task, **options):
        if task != 'COACHING':
            raise AssertionError(f'Unexpected provider task {task}')
        with self.lock:
            index = len(self.inputs)
            turn = packet['session_evidence'][-1]
            self.inputs.append((turn['turn_id'], turn['text']))
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            self.entered[index].set()
            if not self.release[index].wait(5):
                raise AssertionError('Fixture provider was never released')
            message = (OLD, FRESH, THIRD)[index]
            evidence = [turn['turn_id']]
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            result.update(speaker_assignments=[], stack_updates=None,
                          guidance=dict(message=message, confidence='HIGH', evidence_turn_ids=evidence),
                          context_update=dict(open_question=dict(question=message, evidence_turn_ids=evidence),
                                              child_idea_turn_ids=evidence, parent_contribution_turn_ids=[]),
                          learning_update=dict(plan=dict(opportunity='Explore the open question.',
                                                        intended_child_action='Choose what to compare.',
                                                        evidence_turn_ids=evidence), review=None))
            return result
        finally:
            with self.lock:
                self.active -= 1

    def unblock(self):
        for gate in self.release:
            gate.set()


class SupersessionTests(unittest.TestCase):
    def start(self, *, serial=False):
        provider = GatedProvider()
        with patch('src.ede.guided_reasoner.OpenAIReasoner', return_value=provider):
            reasoner = GuidedReasoner(enable_search=False, context_enabled=True, deep_nudges=False)
        if serial:
            reasoner.for_overlapping_generation = None
        engine = Engine(ConversationState('controlled-overlap'), reasoner,
                        require_render_ack=True, stack_enabled=True)
        jobs = CoachingJobs(engine)
        self.addCleanup(jobs.close)
        self.addCleanup(provider.unblock)
        engine.controls(consent_active=True)
        engine.push(event('bridge', 'Maybe the paper needs a fold down the middle.'))
        jobs.submit(200)
        self.assertTrue(provider.entered[0].wait(2))
        return engine, jobs, provider

    def check_pivot_delivery(self, *, serial):
        engine, jobs, provider = self.start(serial=serial)
        first = jobs.future
        engine.push(event('lunch', PIVOT, start=5000))
        self.assertEqual(engine.discussion_boundary['turn_id'], 'lunch')
        jobs.pump(5200)
        if serial:
            self.assertIs(jobs.future, first)
            provider.release[0].set()
            first.result(2)
            jobs.pump(12200)
        self.assertTrue(provider.entered[1].wait(2))
        current = jobs.future
        self.assertIsNot(current, first)
        dispatched = jobs.active_meta[1]
        # The old request needs until 12.2s and the fresh generation takes 3s in both arms.
        provider.release[1].set()
        self.assertIsNone(current.result(2)['error'])
        jobs.pump(dispatched + 3000)
        card = engine.presentation(dispatched + 3000)['card']
        self.assertIsNotNone(card)
        self.assertEqual(card['guidance']['message'], FRESH)
        ack_at = dispatched + 3050
        engine.acknowledge_render(card['display_id'], ack_at)
        jobs.pump(ack_at + 1)
        if not serial:
            self.assertFalse(first.done())
            provider.release[0].set()
            first.result(2)
            jobs.pump(12200)
        self.assertEqual([r['guidance']['message'] for r in engine.state.display_history], [FRESH])
        self.assertEqual(engine.state.interaction_context['child_idea_turn_ids'], ['lunch'])
        self.assertEqual(engine.state.interaction_context['open_question']['question'], FRESH)
        self.assertEqual([turn for turn, _ in provider.inputs], ['bridge', 'lunch'])
        self.assertEqual(jobs.cadence.slots[0]['status'], 'DISPLAYED')
        return dispatched, engine.state.display_history[0]['rendered_at_ms'], provider.peak

    def test_confirmed_pivot_can_reach_render_ack_before_obsolete_request_finishes(self):
        self.assertEqual(self.check_pivot_delivery(serial=True), (12200, 15250, 1))
        self.assertEqual(self.check_pivot_delivery(serial=False), (5200, 8250, 2))

    def test_ordinary_followup_does_not_duplicate_generation(self):
        engine, jobs, provider = self.start()
        first = jobs.future
        engine.push(event('more', 'What if I crease the edges too?', start=5000))
        jobs.pump(5200)
        jobs.pump(10000)
        self.assertIs(jobs.future, first)
        self.assertEqual(len(provider.inputs), 1)
        self.assertIsNone(engine.discussion_boundary)

    def test_corrected_captured_final_starts_fresh_without_waiting_for_old_words(self):
        engine, jobs, provider = self.start()
        old = jobs.future
        corrected = 'The queue at lunch is taking up all our time to eat.'
        engine.push(event('bridge', corrected, kind='TRANSCRIPT_CORRECTED'))
        jobs.pump(1100)
        self.assertTrue(provider.entered[1].wait(2))
        self.assertEqual(provider.inputs[1], ('bridge', corrected))
        self.assertIsNone(engine.discussion_boundary)
        provider.release[1].set()
        jobs.future.result(2)
        jobs.pump(4100)
        card = engine.presentation(4100)['card']
        self.assertEqual(card['guidance']['message'], FRESH)
        engine.acknowledge_render(card['display_id'], 4150)
        provider.release[0].set()
        old.result(2)
        jobs.pump(12200)
        self.assertEqual([r['guidance']['message'] for r in engine.state.display_history], [FRESH])
        self.assertEqual(engine.state.interaction_context['open_question']['question'], FRESH)

    def test_withdrawal_during_overlap_prevents_either_response_from_issuing(self):
        engine, jobs, provider = self.start()
        old = jobs.future
        engine.push(event('lunch', PIVOT, start=5000))
        jobs.pump(5200)
        self.assertTrue(provider.entered[1].wait(2))
        fresh = jobs.future
        engine.controls(consent_active=False)
        jobs.pump(6000)
        provider.unblock()
        old.result(2)
        fresh.result(2)
        jobs.pump(12200)
        self.assertIsNone(engine.presentation(12200)['card'])
        self.assertEqual(engine.state.display_history, [])
        self.assertIsNone(engine.state.interaction_context)

    def test_three_rapid_topic_changes_cannot_queue_three_requests(self):
        engine, jobs, provider = self.start()
        old = jobs.future
        engine.push(event('lunch', PIVOT, start=5000))
        jobs.pump(5200)
        self.assertTrue(provider.entered[1].wait(2))
        middle = jobs.future
        engine.push(event('moon', 'Different question. Where did the Moon come from?', start=6800))
        jobs.pump(7000)
        engine.push(event('map', 'Different question. Could a map be right and still send us the wrong way?', start=7300))
        jobs.pump(7500)
        self.assertEqual(len(provider.inputs), 2)
        provider.release[0].set()
        old.result(2)
        provider.release[1].set()
        middle.result(2)
        jobs.pump(8300)
        self.assertEqual(len(provider.inputs), 2)
        self.assertIsNone(jobs.future)
        self.assertEqual(jobs.cadence.slot['slot_id'], 1)
        self.assertFalse(engine.state.display_history)
        jobs.pump(20200)
        jobs.pump(20201)
        self.assertTrue(provider.entered[2].wait(2))
        self.assertEqual(jobs.active_slot_id, 2)
        self.assertEqual([turn for turn, _ in provider.inputs], ['bridge', 'lunch', 'map'])
        self.assertEqual(provider.peak, 2)
        self.assertEqual(engine.state.display_history, [])
        provider.release[2].set()
        jobs.future.result(2)
        jobs.pump(23201)
        self.assertEqual([r['guidance']['message'] for r in engine.state.display_history], [THIRD])
