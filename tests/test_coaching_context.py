"""Context/policy regressions with authored data, never model-quality scores."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from src.ede.context import coaching_context
from src.ede.contracts import empty_live_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState


def state():
    value = ConversationState('context-fixture', topic='What makes a test fair?')
    value.set_controls(consent_active=True)
    for index in range(36):
        value.append(dict(turn_id=f't{index}', speaker='PARENT' if index % 2 == 0 else 'CHILD',
            speaker_id='adult' if index % 2 == 0 else 'child', transcript_version=1,
            text='What if the first seed was bigger?' if index == 0 else f'Authored turn {index}',
            start_ms=index*1000, end_ms=index*1000+900, input_kind='SYNTHETIC_TEXT',
            asr_confidence=.99, word_timings=[dict(word='fixture',start_ms=index*1000,end_ms=index*1000+900)]))
    return value


class CoachingContextTests(unittest.TestCase):
    def test_complete_evidence_and_uncertainty_survive_without_duplicate_transcripts(self):
        snapshot = state().snapshot(36000)
        snapshot['session_evidence'][4].update(asr_confidence=None, speaker_confidence=None,
            overlap_ms=200, overlap_with_turn_id='t3', role_source='CONTEXT_INFERRED')
        value = coaching_context(snapshot)
        self.assertEqual([turn['turn_id'] for turn in value['session_evidence']],
                         [turn['turn_id'] for turn in snapshot['session_evidence']])
        self.assertEqual(value['session_evidence'][0]['text'], 'What if the first seed was bigger?')
        self.assertIsNone(value['session_evidence'][4]['asr_confidence'])
        self.assertIsNone(value['session_evidence'][4]['speaker_confidence'])
        self.assertEqual(value['session_evidence'][4]['overlap_ms'], 200)
        self.assertEqual(value['session_evidence'][4]['role_source'], 'CONTEXT_INFERRED')
        for key in ('tracks','recent_turns','display_history','private_terms','observations'):
            self.assertNotIn(key, value)
        self.assertNotIn('word_timings', value['session_evidence'][0])
        self.assertLess(len(json.dumps(value)), len(json.dumps(snapshot)))

    def test_projection_preserves_philosophy_child_context_and_inference_status_without_mutation(self):
        snapshot = state().snapshot(36000)
        snapshot['controls']['context_consent_active'] = True
        snapshot['family_context'] = [
            dict(id='philosophy',record_kind='PARENT_PHILOSOPHY',text='Let her test ideas before explaining.',
                 source_session_id='prior',basis='PARENT_STATED'),
            dict(id='learning',record_kind='CHILD_CONTEXT',text='Working on fractions.',basis='PARENT_STATED'),
            dict(id='tentative',record_kind='OBSERVATION',text='May prefer drawing this problem.',
                 basis='INFERRED',confidence='LOW')]
        before = deepcopy(snapshot)
        value = coaching_context(snapshot)
        self.assertEqual([item['id'] for item in value['family_context']], ['philosophy','learning','tentative'])
        self.assertEqual(value['family_context'][0]['source_session_id'], 'prior')
        self.assertEqual(value['family_context'][2]['basis'], 'INFERRED')
        self.assertEqual(value['family_context'][2]['confidence'], 'LOW')
        value['session_evidence'][0]['text'] = 'changed outside state'
        value['family_context'][0]['text'] = 'changed outside state'
        self.assertEqual(snapshot, before)

    def test_context_access_requires_explicit_ongoing_consent(self):
        snapshot = state().snapshot(36000)
        snapshot['family_context'] = [dict(id='philosophy',text='A family preference')]
        for consent in (False, None, 'true', 1):
            snapshot['controls']['context_consent_active'] = consent
            self.assertEqual(coaching_context(snapshot)['family_context'], [])
        snapshot['controls']['context_consent_active'] = True
        self.assertEqual(len(coaching_context(snapshot)['family_context']), 1)

    def test_context_consent_withdrawal_withdraws_card_and_invalidates_pending_judgment(self):
        original = state()
        original.set_controls(context_consent_active=True)
        original.family_context = [dict(id='philosophy',text='Allow an independent attempt.')]
        original.interaction_context = dict(summary='An interpretation using historical context',evidence_turn_ids=['t0'])
        record = dict(display_id='d1',issued_at_ms=36000,delivery_deadline_ms=46000,
                      delivery_status='ISSUED',invalidated=False,rendered_at_ms=None)
        original.active_card = deepcopy(record)
        original.display_history = [record]
        engine = Engine(original)
        candidate = engine.prepare(36000)
        engine.controls(context_consent_active=False)
        self.assertIsNone(original.active_card)
        self.assertIsNone(original.interaction_context)
        self.assertEqual(original.snapshot(36000)['family_context'], [])
        self.assertEqual(engine.commit(candidate,36000)['reason_codes'], ['STALE_STATE_INVALIDATED'])

    def test_correction_clears_working_interpretation_but_keeps_invalidated_guidance_history(self):
        original = state()
        original.interaction_context = dict(summary='Provisional interpretation',evidence_turn_ids=['t0'])
        original.display_history = [dict(display_id='d1',guidance=dict(message='Old suggestion',
            evidence_turn_ids=['t0'],confidence='MEDIUM'),issued_at_ms=36000,rendered_at_ms=None,
            delivery_status='ISSUED',state_version=original.version,invalidated=False)]
        original.append(dict(event_type='TRANSCRIPT_CORRECTED',turn_id='t0',text='I meant equal seeds.',
            start_ms=0,end_ms=900))
        value = coaching_context(original.snapshot(37000))
        self.assertIsNone(value['interaction_context'])
        self.assertEqual(value['session_evidence'][0]['text'], 'I meant equal seeds.')
        self.assertEqual(value['session_evidence'][0]['transcript_version'], 2)
        self.assertTrue(value['guidance_history'][0]['invalidated'])
        self.assertIsNone(value['guidance_history'][0]['rendered_at_ms'])

    @patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-never-sent'})
    def test_live_reasoner_projects_input_and_preserves_existing_output_contract(self):
        snapshot = state().snapshot(36000)
        snapshot['speaker_hypotheses'] = dict(profiles=[])
        value = dict(**empty_live_guidance(snapshot),speaker_assignments=[])
        reasoner = GuidedReasoner(allow_paid_api=True,enable_search=False,feedback_enabled=False)
        with patch.object(reasoner.provider, 'reason', return_value=value) as provider:
            output = reasoner.reason(snapshot)
        sent = provider.call_args.args[0]
        self.assertEqual(sent['context_version'], 'coaching.context.v3')
        self.assertEqual(sent['state_version'], snapshot['state_version'])
        self.assertEqual(len(sent['session_evidence']), 36)
        self.assertEqual(sent['speaker_hypotheses'], snapshot['speaker_hypotheses'])
        self.assertEqual(output['schema_version'], 'guidance.v1.2')
        self.assertIsNone(output['guidance'])

    def test_all_product_platforms_can_acknowledge_only_valid_current_cards(self):
        for platform in ('IOS','ANDROID','MAC','WINDOWS'):
            with self.subTest(platform=platform):
                original = state()
                record = dict(display_id='d1',issued_at_ms=36000,delivery_deadline_ms=46000,
                              delivery_status='ISSUED',invalidated=False,rendered_at_ms=None)
                original.display_history=[record]
                original.active_card=deepcopy(record)
                engine=Engine(original)
                result=engine.acknowledge_render('d1',37000,client_kind=platform)
                self.assertFalse(result['duplicate'])
                self.assertEqual(original.display_history[0]['rendered_by'],platform)
                with self.assertRaises(ValueError): engine.acknowledge_render('foreign',37000,client_kind=platform)
