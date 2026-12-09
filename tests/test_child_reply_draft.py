"""Exercise the same live worker and Governor with authored provider responses."""
from threading import Event
import unittest
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event


class FixtureProvider:
    prompt = 'Authored test responses.'
    max_output_tokens = 2000

    def __init__(self):
        self.inputs = []
        self.entered = Event()
        self.release = Event()

    def request(self, packet, *, task, **options):
        if task != 'COACHING':
            raise AssertionError(f'Unexpected provider task {task}')
        self.inputs.append(packet)
        self.entered.set()
        if not self.release.wait(3):
            raise AssertionError('Draft fixture timed out')
        ids = ['question']
        result = empty_attentive_guidance(packet)
        result.pop('retire_display_id')
        result.update(speaker_assignments=[], stack_updates=None,
            guidance=dict(message='What if we only changed where the pennies sit?', confidence='HIGH',
                          evidence_turn_ids=ids),
            learning_update=dict(plan=dict(opportunity='Compare load positions.',
                intended_child_action='Decide where to put the pennies.', evidence_turn_ids=ids), review=None))
        return result


class ChildReplyDraftTests(unittest.TestCase):
    def setup_draft(self):
        provider = FixtureProvider()
        with patch('src.ede.guided_reasoner.OpenAIReasoner', return_value=provider):
            reasoner = GuidedReasoner(enable_search=False)
        engine = Engine(ConversationState('draft'), reasoner, require_render_ack=True, stack_enabled=True)
        jobs = CoachingJobs(engine)
        self.addCleanup(jobs.close)
        self.addCleanup(provider.release.set)
        engine.controls(consent_active=True)
        engine.push(event('question', 'How could we tell why the bridge bent under the pennies?',
                          role='PARENT', start=100))
        jobs.pump(201)
        engine.push(event('reply', 'Um, I', start=400, kind='TRANSCRIPT_PARTIAL'))
        jobs.pump(501)
        self.assertTrue(provider.entered.wait(2))
        self.assertEqual([turn['turn_id'] for turn in provider.inputs[0]['session_evidence']], ['question'])
        self.assertIn('pending_child_reply', provider.inputs[0])
        return engine, jobs, provider

    def test_holds_ready_draft_until_a_reliable_final_and_records_latency_from_the_reply(self):
        engine, jobs, provider = self.setup_draft()
        provider.release.set()
        jobs.future.result(2)
        jobs.pump(900)
        self.assertIsNone(engine.state.active_card)
        self.assertIsNotNone(jobs.ready_candidate)
        engine.push({**event('reply', "I don't know.", start=400), 'received_at_ms': 1040})
        jobs.pump(1041)
        card = engine.state.active_card
        self.assertIsNotNone(card)
        engine.acknowledge_render(card['display_id'], 1100)
        self.assertEqual(card['delivery_timing']['turn_id'], 'reply')
        self.assertEqual(card['delivery_timing']['child_draft_started_at_ms'], 501)
        self.assertEqual(engine.state.display_history[0]['delivery_timing']['final_to_display_ms'], 60)
        self.assertEqual(len(provider.inputs), 1)

    def test_revised_answer_unreliable_final_and_withdrawal_cannot_release_draft(self):
        for words, confidence, withdrawn in (
            ("I don't know. Wait, maybe the cup slipped.", 1, False),
            ("I don't know.", .1, False),
            ("I don't know.", 1, True),
        ):
            with self.subTest(words=words, confidence=confidence, withdrawn=withdrawn):
                engine, jobs, provider = self.setup_draft()
                provider.release.set()
                jobs.future.result(2)
                jobs.pump(900)
                if withdrawn:
                    engine.controls(consent_active=False)
                else:
                    engine.push({**event('reply', words, start=400), 'asr_confidence': confidence})
                jobs.pump(1040)
                self.assertEqual(engine.state.display_history, [])
                self.assertIsNone(jobs.ready_candidate)
