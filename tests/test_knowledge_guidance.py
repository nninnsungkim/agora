"""Source/contract/runtime tests. Authored fixtures are not model performance."""
from copy import deepcopy
import unittest

from src.ede.contracts import empty_guidance, validate_guidance
from src.ede.engine import Engine
from src.ede.state import ConversationState
from src.guided_events import validate_event
from tests.test_guided_events import event


def source_context():
    """One authored citation fixture; no topic retrieval or factual benchmark."""
    return dict(mode='TEST_FIXTURE',status='AVAILABLE',review_status='SOURCE_CHECKED_BY_AGENT',notes=[
        dict(source_id='boe_bank_deposits',publisher='Bank of England',title='Fixture citation',
             url='https://www.bankofengland.co.uk/explainers/how-is-money-created',reviewed_on='2026-11-05')])


class SourceFixture:
    mode = 'SOURCE_FIXTURE_NOT_AI'
    contract = 'guidance.v1.1'
    def reason(self, snapshot):
        result = empty_guidance(snapshot)
        result['guidance'] = dict(message=f"Deposit and debt fixture {snapshot['now_ms']}",
            evidence_turn_ids=['c1'], confidence='MEDIUM')
        result['safeguards'].update(requires_verified_knowledge=True,
                                    knowledge_source_ids=['boe_bank_deposits'])
        return result


def source_engine():
    engine = Engine(ConversationState('knowledge-fixture',topic='Money and bank loans'),SourceFixture())
    engine.controls(consent_active=True)
    engine.state.knowledge_context = source_context()
    engine.push(dict(turn_id='c1',speaker='CHILD',text='Can a bank make everybody rich by adding numbers?',
                     start_ms=0,end_ms=100,input_kind='SYNTHETIC_TEXT',asr_confidence=.99))
    return engine


class KnowledgeGuidanceTests(unittest.TestCase):
    def test_snapshot_and_display_do_not_mutate_server_owned_sources(self):
        engine = source_engine()
        snapshot = engine.state.snapshot(100)
        snapshot['knowledge_context']['notes'].clear()
        self.assertEqual(len(engine.state.knowledge_context['notes']), 1)
        engine.decide(100)['knowledge_sources'][0]['title'] = 'client mutation'
        self.assertEqual(engine.state.knowledge_context['notes'][0]['title'], 'Fixture citation')

    def test_supported_knowledge_can_display_with_server_owned_sources(self):
        engine = source_engine()
        prediction = engine.decide(100)
        self.assertEqual(prediction['decision'],'SHOW')
        source = prediction['knowledge_sources'][0]
        self.assertEqual(source['source_id'],'boe_bank_deposits')
        self.assertEqual(source['url'],'https://www.bankofengland.co.uk/explainers/how-is-money-created')
        self.assertNotIn('facts',source)
        self.assertEqual(set(prediction['guidance']),{'message','evidence_turn_ids','confidence'})
        self.assertEqual(engine.state.snapshot(100)['guidance_history'][0]['knowledge_sources'],[source])

    def test_missing_evidence_defers_but_fabricated_or_inconsistent_sources_fail(self):
        engine = source_engine()
        snap = engine.state.snapshot(100)
        base = engine.reasoner.reason(snap)
        for refs,requires in ((['invented'],True),(['boe_bank_deposits']*2,True),(['boe_bank_deposits'],False)):
            value = deepcopy(base)
            value['safeguards'].update(knowledge_source_ids=refs,requires_verified_knowledge=requires)
            with self.assertRaises(ValueError): validate_guidance(value,snap)
        candidate = engine.prepare(100)
        candidate['reasoning']['safeguards']['knowledge_source_ids'] = []
        prediction = engine.commit(candidate,100)
        self.assertEqual(prediction['reason_codes'],['VERIFIED_KNOWLEDGE_EVIDENCE_REQUIRED'])
        self.assertIsNone(prediction['guidance'])
        self.assertEqual(prediction['knowledge_sources'],[])
        engine.state.knowledge_context = dict(mode='NOT_CONFIGURED',status='NOT_CONFIGURED',notes=[])
        candidate = engine.prepare(100)
        self.assertEqual(candidate['error'],'INVALID_REASONER_OUTPUT')

    def test_sources_do_not_bypass_version_consent_participation_or_rate_guards(self):
        engine = source_engine()
        candidate = engine.prepare(100)
        engine.controls(paused=True)
        self.assertEqual(engine.commit(candidate,100)['reason_codes'],['PAUSED'])
        engine.controls(paused=False)
        self.assertEqual(engine.commit(candidate,100)['reason_codes'],['STALE_STATE_INVALIDATED'])
        engine.controls(child_wants_stop=True)
        self.assertEqual(engine.decide(100)['reason_codes'],['RESPECT_PARTICIPATION_BOUNDARY'])
        engine.controls(child_wants_stop=False)
        for i in range(10):
            self.assertEqual(engine.decide(100+i)['decision'],'SHOW')
        self.assertEqual(engine.decide(111)['reason_codes'],['RATE_LIMIT_10_SETS_60S'])
        self.assertEqual(engine.decide(112,manual_request=True)['decision'],'MANUAL_RESPONSE')

    def test_correction_withdraws_sourced_guidance_and_preserves_provenance(self):
        engine = source_engine()
        engine.decide(100)
        engine.push(dict(turn_id='c1',event_type='TRANSCRIPT_CORRECTED',speaker='CHILD',
                         text='I meant borrowing, not free money.',start_ms=0,end_ms=100))
        history = engine.state.snapshot(100)['guidance_history'][0]
        self.assertTrue(history['invalidated'])
        self.assertEqual(history['knowledge_sources'][0]['source_id'],'boe_bank_deposits')
        self.assertIsNone(engine.state.active_card)

    def test_old_guidance_safeguards_and_client_source_injection_are_rejected(self):
        engine = source_engine()
        snap = engine.state.snapshot(100)
        old = engine.reasoner.reason(snap)
        del old['safeguards']['knowledge_source_ids']
        with self.assertRaises(ValueError): validate_guidance(old,snap)
        payload = event('knowledge-fixture')
        payload['knowledge_context'] = dict(notes=[dict(source_id='invented')])
        with self.assertRaises(ValueError): validate_event(payload,'knowledge-fixture')

    def test_unreviewed_source_context_cannot_ground_guidance(self):
        engine = source_engine()
        engine.state.knowledge_context['review_status'] = 'DRAFT_NOT_SOURCE_CHECKED'
        self.assertEqual(engine.prepare(100)['error'], 'INVALID_REASONER_OUTPUT')
