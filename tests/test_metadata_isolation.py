"""Optional annotation failures must not weaken core delivery safeguards."""
from copy import deepcopy
import unittest

from src.ede.contracts import empty_attentive_guidance, isolate_optional_metadata
from src.ede.context import coaching_request_context
from tests.test_durable_guidance import ready, guide, FIRST, NEXT
from tests.test_coaching_preparation import event


def bad_review():
    return dict(opportunity_id='missing-opportunity', parent_use_turn_ids=[],
                child_response_turn_ids=['c1'], observation='An unsupported old observation.')


def annotated(snapshot):
    result = guide(snapshot, NEXT, replace=bool(snapshot.get('active_guidance')))
    result['learning_update']['review'] = bad_review()
    return result


class MetadataIsolationTests(unittest.TestCase):
    def engine(self):
        engine = ready()
        engine.reference_delivery = True
        self.addCleanup(engine.close)
        return engine

    def previous_card(self, engine):
        engine.push(event('p1', 'What do you think?', role='PARENT', start=120))
        shown = engine.decide(300)
        self.assertTrue(shown.get('issued'), shown)
        engine.acknowledge_render(shown['display_id'], 350)
        return engine.state.learning_history[0]['opportunity_id']

    def test_new_inquiry_does_not_become_child_response_to_previous_opportunity(self):
        engine = self.engine()
        opportunity = self.previous_card(engine)
        engine.push(event('c2', 'I tried it and found the corner.', start=410))
        engine.push(event('c3', 'Different question. What makes the wheel wobble?', start=650))
        snapshot = engine.state.snapshot(900)
        snapshot['discussion_boundary'] = dict(start_ms=650, state_version=snapshot['state_version'], turn_id='c3')
        pending = coaching_request_context(snapshot)['learning_followup_work']
        self.assertEqual(pending['later_child_turn_ids'], ['c2'])
        result = guide(snapshot, NEXT, replace=True)
        result['learning_update']['review'] = dict(opportunity_id=opportunity, parent_use_turn_ids=[],
            child_response_turn_ids=['c3'], observation='Asked a question about a wheel.')
        clean, issues = isolate_optional_metadata(result,snapshot)
        self.assertEqual(clean['guidance'], result['guidance'])
        self.assertIsNone(clean['learning_update']['review'])
        self.assertIn('LEARNING_RESPONSE_BELONGS_TO_NEW_INQUIRY',[i['reason'] for i in issues])
        result['learning_update']['review']['child_response_turn_ids'] = ['c2']
        clean, _ = isolate_optional_metadata(result,snapshot)
        self.assertEqual(clean['learning_update']['review']['child_response_turn_ids'], ['c2'])

    def test_auxiliary_review_cannot_hide_a_null_guidance_participation_boundary(self):
        engine = self.engine()
        opportunity = self.previous_card(engine)
        engine.push(event('c2', 'I want to stop now.', start=410))
        snapshot = engine.state.snapshot(800)
        result = empty_attentive_guidance(snapshot)
        result['safeguards']['participation_boundary_turn_ids'] = ['c2']
        result['learning_update'] = dict(plan=None, review=dict(opportunity_id=opportunity,
            parent_use_turn_ids=[], child_response_turn_ids=['c2'], observation='Asked to stop.'))
        clean, issues = isolate_optional_metadata(result,snapshot)
        self.assertEqual(clean['safeguards'], result['safeguards'])
        self.assertIsNone(clean['learning_update'])
        self.assertEqual(issues[0]['reason'], 'LEARNING_UPDATE_AT_PARTICIPATION_BOUNDARY')
        result['safeguards']['participation_boundary_turn_ids'] = ['no-such-turn']
        with self.assertRaises(ValueError):
            isolate_optional_metadata(result,snapshot)

    def test_previous_refusal_only_expires_for_evidenced_new_child_work(self):
        engine = self.engine()
        engine.push(event('stop', 'No more folding.', start=400))
        engine.push(event('new', 'Different question. Why does a wheel wobble?', start=800))
        snap = engine.state.snapshot(1000)
        snap.update(guidance_stack=[], discussion_boundary=dict(turn_id='new', start_ms=800))
        output = guide(snap, 'Does the wheel wobble when it is standing still?')
        output['safeguards']['participation_boundary_turn_ids'] = ['stop']
        effective, issues = isolate_optional_metadata(output, snap)
        self.assertEqual(effective['safeguards']['participation_boundary_turn_ids'], [])
        self.assertEqual(issues[0]['reason'], 'SPOKEN_BOUNDARY_PRECEDES_CHILD_INQUIRY')
        self.assertEqual(output['safeguards']['participation_boundary_turn_ids'], ['stop'])
        for condition in ('no pivot', 'parent pivot', 'uncertain', 'old evidence', 'current refusal',
                          'bad source', 'parent paused'):
            with self.subTest(condition=condition):
                sample, request = deepcopy(snap), deepcopy(output)
                if condition == 'no pivot':
                    sample.pop('discussion_boundary')
                elif condition == 'parent pivot':
                    sample['session_evidence'][-1]['speaker'] = 'PARENT'
                elif condition == 'uncertain':
                    sample['session_evidence'][-1]['asr_confidence'] = .2
                elif condition == 'old evidence':
                    request['learning_update']['plan']['evidence_turn_ids'] = ['stop']
                elif condition == 'current refusal':
                    request['safeguards']['participation_boundary_turn_ids'] = ['new']
                elif condition == 'bad source':
                    request['safeguards']['participation_boundary_turn_ids'] = ['missing']
                else:
                    sample['controls']['paused'] = True
                with self.assertRaises(ValueError):
                    isolate_optional_metadata(request, sample)

    def test_premature_use_is_discarded_without_losing_exact_guidance(self):
        engine = self.engine(); opportunity = self.previous_card(engine)
        engine.push(event('c2', 'Maybe it is a different question.', start=400))
        raw = []
        def build(snapshot):
            result = guide(snapshot, NEXT, replace=True)
            result['learning_update']['review'] = dict(opportunity_id=opportunity,
                parent_use_turn_ids=['p1'], child_response_turn_ids=['c2'],
                observation='The parent used the earlier guide.')
            raw.append(deepcopy(result)); return result
        engine.reasoner.build = build
        candidate = engine.prepare(600)
        engine.push(event('c3', 'The pencil is over here.', role='PARENT', start=700))
        result = engine.commit(candidate, 900)
        self.assertTrue(result.get('issued'), result)
        self.assertEqual(result['guidance'], raw[0]['guidance'])
        self.assertEqual(result['original_reasoning'], raw[0])
        self.assertIsNone(result['reasoning']['learning_update']['review'])
        self.assertEqual(result['metadata_issues'][0]['reason'], 'LEARNING_RESPONSE_PRECEDES_PLAN')
        self.assertEqual(engine.state.learning_history[0]['reviews'], [])
        self.assertEqual(len(engine.state.learning_history), 2)
        engine.acknowledge_render(result['display_id'], 950)
        context = coaching_request_context(engine.state.snapshot(1000))
        self.assertTrue(all(not r['reviews'] for r in context['learning_history']))
        self.assertNotIn('original_reasoning', context)

    def test_invalid_child_attention_is_quarantined_not_relabelled(self):
        for ids in (['p1'], ['missing'], ['c1']):
            with self.subTest(ids=ids):
                engine = self.engine()
                engine.push(event('p1', 'And then?', role='PARENT', start=120))
                engine.push(event('c2', 'Let me compare them.', start=300))
                def build(snapshot):
                    result = guide(snapshot)
                    result['attention']['child_working_turn_ids'] = ids
                    return result
                engine.reasoner.build = build
                result = engine.decide(500)
                self.assertTrue(result.get('issued'), result)
                self.assertEqual(result['reasoning']['attention']['child_working_turn_ids'], [])
                self.assertEqual(result['original_reasoning']['attention']['child_working_turn_ids'], ids)
                self.assertEqual(engine.state.turns['p1']['speaker'], 'PARENT')

    def test_valid_review_and_attention_are_preserved(self):
        engine = self.engine(); opportunity = self.previous_card(engine)
        engine.push(event('p2', 'What changes if we compare the same amount?', role='PARENT', start=400))
        engine.push(event('c2', 'Then shape is the part I changed.', start=600))
        def build(snapshot):
            result = guide(snapshot, NEXT, replace=True)
            result['attention']['child_working_turn_ids'] = ['c2']
            result['learning_update']['review'] = dict(opportunity_id=opportunity,
                parent_use_turn_ids=['p2'], child_response_turn_ids=['c2'],
                observation='The parent suggested a comparison and the child named the changed variable.')
            return result
        engine.reasoner.build = build
        result = engine.decide(800)
        self.assertTrue(result.get('issued'), result)
        self.assertEqual(result['metadata_issues'], [])
        self.assertNotIn('original_reasoning', result)
        self.assertEqual(result['reasoning']['attention']['child_working_turn_ids'], ['c2'])
        self.assertEqual(len(engine.state.learning_history[0]['reviews']), 1)
        self.assertEqual(engine.state.learning_history[0]['reviews'][0]['causal_effect'], 'NOT_ESTABLISHED')

    def test_multiple_auxiliary_errors_do_not_modify_message_or_input(self):
        engine = self.engine(); snapshot = engine.state.snapshot(200)
        raw = annotated(snapshot); raw['attention']['child_working_turn_ids'] = ['missing']
        original = deepcopy(raw)
        effective, issues = isolate_optional_metadata(raw, snapshot)
        self.assertEqual(raw, original)
        self.assertEqual(effective['guidance'], original['guidance'])
        self.assertEqual(len(issues), 2)

    def test_silence_with_bad_review_does_not_create_learning_or_a_card(self):
        engine = self.engine()
        def build(snapshot):
            result = empty_attentive_guidance(snapshot)
            result['learning_update'] = dict(plan=None, review=bad_review())
            return result
        engine.reasoner.build = build
        result = engine.decide(200)
        self.assertEqual(result['decision'], 'WAIT')
        self.assertEqual(engine.state.learning_history, [])
        self.assertEqual(engine.state.display_history, [])
        self.assertIsNone(result['reasoning']['learning_update'])

    def test_core_faults_are_not_salvaged_by_discarding_bad_metadata(self):
        for fault in ('citation', 'plan', 'version', 'history', 'retirement', 'knowledge', 'confidence', 'schema'):
            with self.subTest(fault=fault):
                engine = self.engine()
                def build(snapshot):
                    result = annotated(snapshot)
                    if fault == 'citation': result['guidance']['evidence_turn_ids'] = ['missing']
                    elif fault == 'plan': result['learning_update']['plan']['evidence_turn_ids'] = ['missing']
                    elif fault == 'version': result['state_version'] += 10
                    elif fault == 'history': result['safeguards']['context_source_ids'] = ['missing']
                    elif fault == 'retirement': result['retire_display_id'] = 'another-card'
                    elif fault == 'knowledge': result['safeguards']['requires_verified_knowledge'] = True
                    elif fault == 'confidence': result['guidance']['confidence'] = 'LOW'
                    elif fault == 'schema': result['attention']['child_working_turn_ids'] = 'c1'
                    return result
                engine.reasoner.build = build
                result = engine.decide(200)
                self.assertFalse(result.get('issued'), result)

    def test_reflection_and_participation_ambiguity_remain_hard_failures(self):
        for fault in ('reflection', 'boundary', 'ungrounded_praise'):
            with self.subTest(fault=fault):
                engine = self.engine()
                def build(snapshot):
                    result = annotated(snapshot)
                    result['attention']['child_working_turn_ids'] = ['missing']
                    if fault == 'reflection': result['attention']['reflection_exchange_id'] = 'missing'
                    elif fault == 'boundary':
                        result['attention']['child_working_turn_ids'].append('c1')
                        result['safeguards']['participation_boundary_turn_ids'] = ['c1']
                    else: result['learning_update']['plan']['intended_child_action'] = None
                    return result
                engine.reasoner.build = build
                result = engine.decide(200)
                self.assertFalse(result.get('issued'), result)
                if fault == 'ungrounded_praise':
                    self.assertEqual(result['reason_codes'], ['REFLECTION_NEEDS_INTERACTION_EVIDENCE'])

    def test_corrected_source_and_permission_cycles_still_reject_pending(self):
        for change in ('TRANSCRIPT_CORRECTED', 'TRANSCRIPT_RETRACTED', 'SPEAKER_REASSIGNED', 'consent_active', 'context_consent_active', 'paused', 'child_wants_stop'):
            with self.subTest(change=change):
                engine = self.engine(); engine.controls(context_consent_active=True)
                engine.reasoner.build = annotated; candidate = engine.prepare(200)
                if change.startswith('TRANSCRIPT') or change == 'SPEAKER_REASSIGNED':
                    engine.push(event('c1', 'That was not what I said.', kind=change))
                else:
                    before = engine.state.controls[change]
                    engine.controls(**{change: not before}); engine.controls(**{change: before})
                self.assertFalse(engine.commit(candidate, 400).get('issued'))

    def test_governor_cap_and_render_lease_unchanged_after_quarantine(self):
        engine = self.engine(); engine.reasoner.build = annotated
        engine.state.display_history = [dict(display_id=f'd{i}', automatic=True,
            issued_at_ms=100, rendered_at_ms=120, displayed_at_ms=120, invalidated=False) for i in range(10)]
        self.assertEqual(engine.decide(200)['reason_codes'], ['RATE_LIMIT_10_SETS_60S'])
        engine = self.engine(); engine.reasoner.build = annotated
        shown = engine.decide(200)
        self.assertTrue(shown.get('issued'), shown)
        with self.assertRaises(ValueError): engine.acknowledge_render(shown['display_id'], 5201)

    def test_immediate_mode_does_not_drop_a_timing_annotation(self):
        engine = self.engine(); engine.reference_delivery = False
        engine.reasoner.build = annotated
        result = engine.decide(200)
        self.assertFalse(result.get('issued'))
        self.assertEqual(result['validation_error'], 'UNKNOWN_LEARNING_OPPORTUNITY')


if __name__ == '__main__':
    unittest.main()
