"""Default single judgment and compact applicability path; authored outputs only."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from src.ede.contracts import empty_attentive_guidance
from tests.test_coaching_preparation import event, proposal


class DirectCoachingTests(unittest.TestCase):
    def engine(self, *, reference_delivery=True):
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-key'},clear=True):
            reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False,reference_delivery=reference_delivery)
            engine=Engine(ConversationState('direct-test'),reasoner)
        self.assertFalse(reasoner.deep_nudges)
        self.assertTrue(engine.relevance_enabled)
        engine.controls(consent_active=True)
        engine.push(event('c1','Both cars went on different ramps.'))
        return engine

    def test_current_valid_generation_reaches_parent_without_second_model_request(self):
        engine=self.engine()
        with patch.object(engine.reasoner.provider,'reason',side_effect=lambda s:{**proposal(s),'speaker_assignments':[]}) as generate, \
             patch.object(engine.reasoner.provider,'request') as check:
            candidate=engine.prepare(200)
            # Quality-first delay remains allowed; state/evidence must still match.
            result=engine.commit(candidate,12200)
        self.assertTrue(result['issued']);self.assertFalse(result['displayed'])
        self.assertEqual(generate.call_count,1);check.assert_not_called()
        self.assertTrue(engine.acknowledge_render(result['display_id'],12250)['acknowledged'])
        self.assertEqual(engine.preparation.records,[])

    def test_explicit_immediate_mode_still_uses_small_check_after_new_speech(self):
        from src.ede.relevance import SCHEMA
        engine=self.engine(reference_delivery=False)
        with patch.object(engine.reasoner.provider,'reason',side_effect=lambda s:{**proposal(s),'speaker_assignments':[]}) as generate:
            draft=engine.prepare(200)
        engine.push(event('c2','I found the pencil.',start=300))
        self.assertEqual(engine.commit(draft,500)['reason_codes'],['STALE_STATE_INVALIDATED'])
        original=deepcopy(draft['reasoning'])
        def check(value,**options):
            self.assertEqual(options['task'],'RELEVANCE_CHECK')
            self.assertEqual(options['output_schema'],SCHEMA)
            self.assertEqual(options['max_output_tokens'],256)
            self.assertEqual(options['reasoning_effort'],'low')
            self.assertNotIn('response',options['output_schema']['properties'])
            return dict(state_version=value['state_version'],verdict='KEEP',
                evidence_turn_ids=['c2'],reason='Authored still-applicable decision.')
        with patch.object(engine.reasoner.provider,'request',side_effect=check) as request:
            result=engine.commit(engine.prepare(600),800)
        self.assertEqual(generate.call_count,1);self.assertEqual(request.call_count,1)
        self.assertTrue(result['issued'])
        self.assertEqual(result['guidance'],original['guidance'])
        self.assertEqual(draft['reasoning'],original)
        self.assertTrue(engine.acknowledge_render(result['display_id'],850)['acknowledged'])

    def test_current_silence_is_final_without_a_review_or_fabricated_card(self):
        engine=self.engine()
        with patch.object(engine.reasoner.provider,'reason',side_effect=lambda s:{**empty_attentive_guidance(s),'speaker_assignments':[]}), \
             patch.object(engine.reasoner.provider,'request') as check:
            result=engine.commit(engine.prepare(200),400)
        self.assertEqual(result['reason_codes'],['NO_ADDED_GUIDANCE_VALUE'])
        check.assert_not_called()
        self.assertEqual(engine.state.display_history,[])
        self.assertEqual(engine.preparation.records,[])


if __name__=='__main__':unittest.main()
