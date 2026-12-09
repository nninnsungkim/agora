"""Offline assembly checks; projections of saved outputs are not new AI results."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from src.ede.attention import admission_reason
from src.ede.nudge import assemble_review, decision, validate_review
from tests.test_coaching_preparation import event
from tests.test_deep_nudges import authored_review, compact_selection, held_draft
from tests.archive_fixtures import requires_archive


requires_audit = requires_archive('reports/review-evidence-20261113/retest/audit.json')


class NudgeAssemblyTests(unittest.TestCase):
    def archived(self, case):
        audit=json.loads(Path('reports/review-evidence-20261113/retest/audit.json').read_text(encoding='utf-8'))
        run=next(r for r in audit['runs'] if r['case_id']==case)
        request=next(q for q in run['requests'] if q['task']=='NUDGE_REVIEW')
        snapshot=deepcopy(request['input']['current_context'])
        snapshot['latest_turn']=next(t for t in snapshot['session_evidence'] if t['turn_id']==snapshot['latest_turn_id'])
        snapshot['display_history']=[]
        record={'_reasoning':deepcopy(request['input']['original_draft'])}
        return snapshot,record,deepcopy(request['output'])

    @requires_audit
    def test_saved_magnet_message_gets_plan_and_exact_selected_exchange_sources(self):
        snapshot,record,old=self.archived('magnet-opportunity-resolved')
        original=deepcopy(old)
        with self.assertRaisesRegex(ValueError,'GUIDANCE_REQUIRES_LEARNING_PLAN'):
            validate_review(old,snapshot,record)
        selected=compact_selection(old)  # Explicit offline projection, not a model call.
        actual=assemble_review(selected,snapshot,record)
        response=decision(actual,snapshot)
        self.assertEqual(old,original)
        self.assertEqual(response['guidance']['message'],old['response']['guidance']['message'])
        self.assertEqual(set(response['guidance']['evidence_turn_ids']),{'t3','t4','t5'})
        self.assertIsNone(response['learning_update']['plan']['intended_child_action'])
        self.assertEqual(response['learning_update']['plan']['opportunity'],selected['contribution']['addition'])
        self.assertIsNone(response['learning_update']['review'])
        self.assertIsNone(admission_reason(response,snapshot))

    @requires_audit
    def test_saved_fairness_boundary_is_not_erased_to_make_a_card(self):
        snapshot,record,old=self.archived('fairness-parent-insight')
        selected=compact_selection(old)
        self.assertEqual(selected['safeguards']['participation_boundary_turn_ids'],['t5'])
        with self.assertRaisesRegex(ValueError,'LEARNING_UPDATE_AT_PARTICIPATION_BOUNDARY'):
            assemble_review(selected,snapshot,record)
        self.assertEqual(selected['safeguards']['participation_boundary_turn_ids'],['t5'])

    @requires_audit
    def test_authored_reflection_without_a_boundary_can_keep_child_action_null(self):
        snapshot,record,old=self.archived('fairness-parent-insight')
        selected=compact_selection(old)
        # Counterfactual fixture only. Never rewrite the recorded model output.
        selected['safeguards']['participation_boundary_turn_ids']=[]
        result=assemble_review(selected,snapshot,record)
        self.assertIsNone(result['response']['learning_update']['plan']['intended_child_action'])
        self.assertIsNone(admission_reason(result['response'],snapshot))
        self.assertEqual(old['response']['safeguards']['participation_boundary_turn_ids'],['t5'])

    def test_compact_current_review_issues_but_later_speech_still_invalidates_it(self):
        for overtaken in (False,True):
            with self.subTest(overtaken=overtaken):
                engine,_=held_draft()
                engine.reasoner.checker=lambda s,r: assemble_review(compact_selection(authored_review(s,r)),s,r)
                candidate=engine.prepare(400)
                if overtaken:engine.push(event('c2','Actually that was a different ramp.',start=500))
                result=engine.commit(candidate,700)
                if overtaken:
                    self.assertEqual(result['reason_codes'],['STALE_STATE_INVALIDATED'])
                    self.assertFalse(result.get('issued',False))
                else:
                    self.assertTrue(result['issued'])
                    self.assertFalse(result['displayed'])
                    self.assertTrue(engine.acknowledge_render(result['display_id'],750)['acknowledged'])

    def test_wait_keeps_safeguards_but_never_becomes_an_approval(self):
        engine,_=held_draft()
        snapshot=engine.state.snapshot(400);record=engine.preparation.records[0]
        selected=compact_selection(authored_review(snapshot,record,'WAIT'))
        selected['safeguards']['participation_boundary_turn_ids']=['c1']
        result=assemble_review(selected,snapshot,record)
        self.assertEqual(result['verdict'],'WAIT')
        self.assertIsNone(result['response'])
        output=decision(result,snapshot)
        self.assertEqual(output['safeguards']['participation_boundary_turn_ids'],['c1'])
        self.assertIsNone(output['guidance']);self.assertIsNone(output['learning_update'])
        # Unknown source IDs still cannot be smuggled through a null guidance.
        selected['safeguards']['context_source_ids']=['foreign']
        with self.assertRaises(ValueError):assemble_review(selected,snapshot,record)

    def test_model_cannot_inject_execution_metadata_or_learning_claims(self):
        engine,_=held_draft()
        snapshot=engine.state.snapshot(400);record=engine.preparation.records[0]
        for key,value in [('learning_update',{'review':'invented use'}),('knowledge_request',{}),
                          ('response',{}),('retire_display_id','other')]:
            with self.subTest(key=key):
                selected=compact_selection(authored_review(snapshot,record))
                selected[key]=value
                with self.assertRaisesRegex(ValueError,'additionalProperties'):
                    assemble_review(selected,snapshot,record)

    @requires_audit
    def test_no_unknown_frame_or_wrong_version_is_repaired(self):
        snapshot,record,old=self.archived('magnet-opportunity-resolved')
        selected=compact_selection(old)
        selected['attention']['reflection_exchange_id']='invented'
        with self.assertRaisesRegex(ValueError,'INVALID_REFLECTION_EXCHANGE'):
            assemble_review(selected,snapshot,record)
        selected=compact_selection(old);selected['state_version']-=1
        with self.assertRaisesRegex(ValueError,'NUDGE_REVIEW_STATE_MISMATCH'):
            assemble_review(selected,snapshot,record)

    @requires_archive('reports/review-assembly-20261114/real/audit.json')
    def test_saved_compact_excerpt_capitalization_does_not_reject_identical_words(self):
        from evaluations.coaching_loop.review_evidence import validation_context
        path=Path('reports/review-assembly-20261114/real/audit.json')
        audit=json.loads(path.read_text(encoding='utf-8'))
        run=next(r for r in audit['runs'] if r['case_id']=='magnet-opportunity-resolved')
        request=next(q for q in run['requests'] if q['task']=='NUDGE_REVIEW')
        snapshot,record=validation_context(request['input'])
        selected=deepcopy(request['output'])
        self.assertNotIn(selected['contribution']['message_excerpt'],selected['guidance']['message'])
        result=assemble_review(selected,snapshot,record)
        self.assertEqual(result['response']['guidance']['message'],selected['guidance']['message'])
        self.assertIsNone(admission_reason(result['response'],snapshot))
        self.assertEqual(request['output'],selected)
        selected['contribution']['message_excerpt']='Offering the answer builds independence.'
        with self.assertRaisesRegex(ValueError,'ADDED_VALUE_MUST_BE_IN_MESSAGE'):
            assemble_review(selected,snapshot,record)


if __name__=='__main__':unittest.main()
