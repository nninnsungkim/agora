"""Saved browser evidence checks, with no browser, provider or model calls."""
from copy import deepcopy
import unittest

from evaluations.coaching_loop.validate_parent_child_replay import validate_parent_child_replay


def fixture():
    source=[dict(role='Father',text='What might be inside?'),
            dict(role='Daughter',text='Maybe two ropes.'),
            dict(role='Father',text='Which pull could tell us?')]
    protocol=dict(id='case',source_turns=source,role_mapping={'Father':'PARENT','Daughter':'CHILD'},
        source=dict(source_duration_ms=None),timing_estimate=dict(kind='REPLAY_ESTIMATE_EXPLICIT'))
    turns=[dict(turn_id=f't{i}',speaker=protocol['role_mapping'][row['role']],text=row['text'],
        transcript_version=1,transcript_status='FINAL',start_ms=at-50,end_ms=at)
        for i,(row,at) in enumerate(zip(source,(100,300,600)),1)]
    events=[dict(turn,event_type='TRANSCRIPT_FINAL',received_at_ms=turn['end_ms'],state_version=i)
            for i,turn in enumerate(turns,1)]
    request=dict(task='COACHING',started_at_ms=200,completed_at_ms=350,error=None,
        input=dict(state_version=1,session_evidence=deepcopy(turns[:1])),
        output=dict(guidance=dict(message='Imagine another connection that could produce the same movement.')))
    card=dict(display_id='d1',state_version=1,issued_at_ms=360,rendered_at_ms=380,
        delivery_deadline_ms=1000,delivery_status='RENDER_CONFIRMED',guidance=deepcopy(request['output']['guidance']))
    run=dict(case_id='case',artifact_folder='.',status='COMPLETED',preloaded_turn_count=0,
        source_duration_ms=None,timing_basis='REPLAY_ESTIMATE_EXPLICIT',final_transcript=turns,
        feed_errors=[],browser_errors=[],server_errors=[],events=events,requests=[request],displays=[card],
        presentation_events=[dict(action='REPLACE',display_id='d1',at_ms=360),
                             dict(action='RENDER_CONFIRMED',display_id='d1',at_ms=380)],
        dom=[dict(text=card['guidance']['message'],server_dom_ms=365,server_frame_ms=370)])
    audit=dict(mode='REAL_MODEL_PUBLISHED_PARENT_CHILD_TEXT',status='COMPLETED',max_requests=1,
        paid_calls=1,protected_unchanged=True,source_duration_ms=None,timing_basis='REPLAY_ESTIMATE_EXPLICIT',
        request_log=[dict(deepcopy(request),attempt_number=1,case_id='case',artifact_folder='.',status='COMPLETED')],
        runs=[run])
    return audit,{'case':protocol}


class ParentChildReplayValidationTests(unittest.TestCase):
    def check(self,audit,protocols):
        result=validate_parent_child_replay(audit,protocols)
        return result,{row['code'] for row in result['issues']}

    def update_journal(self,audit):
        journal=audit['request_log'][0]
        journal.update(deepcopy(audit['runs'][0]['requests'][0]))

    def test_source_request_browser_and_budget_cross_checks_pass(self):
        audit,protocols=fixture()
        result,codes=self.check(audit,protocols)
        self.assertTrue(result['valid'],codes)
        self.assertEqual(result['counts']['source_turns_expected'],3)
        self.assertEqual(result['counts']['browser_cards_verified'],1)
        self.assertEqual(result['counts']['fresh_finals_during_requests'],1)
        self.assertFalse(result['learning_effect_measured'])
        self.assertFalse(result['parent_reading_measured'])

    def test_future_child_answer_is_rejected_even_when_journal_repeats_it(self):
        audit,protocols=fixture()
        run=audit['runs'][0]
        run['requests'][0]['input']['session_evidence'].append(deepcopy(run['final_transcript'][1]))
        self.update_journal(audit)
        result,codes=self.check(audit,protocols)
        self.assertFalse(result['valid'])
        self.assertIn('FUTURE_OR_CHANGED_REQUEST_EVIDENCE',codes)

    def test_capture_version_can_precede_new_final_received_before_dispatch(self):
        audit,protocols=fixture()
        # Capture v1, then receive v2 just before the actual request starts.
        audit['runs'][0]['events'][1]['received_at_ms']=195
        result,codes=self.check(audit,protocols)
        self.assertTrue(result['valid'],codes)

    def test_exact_source_punctuation_and_role_cannot_be_rephrased(self):
        for field,value in [('text','Which pull would tell us?'),('speaker','CHILD'),('turn_id','renamed')]:
            with self.subTest(field=field):
                audit,protocols=fixture()
                audit['runs'][0]['final_transcript'][-1][field]=value
                result,codes=self.check(audit,protocols)
                self.assertFalse(result['valid'])
                self.assertIn('SOURCE_TRANSCRIPT_MISMATCH',codes)

    def test_request_text_edit_is_not_accepted_as_the_received_original(self):
        audit,protocols=fixture()
        audit['runs'][0]['requests'][0]['input']['session_evidence'][0]['text']='Tell me what is inside.'
        self.update_journal(audit)
        _,codes=self.check(audit,protocols)
        self.assertIn('FUTURE_OR_CHANGED_REQUEST_EVIDENCE',codes)

    def test_matching_a_fake_server_ack_is_insufficient_without_browser_paint(self):
        audit,protocols=fixture()
        audit['runs'][0]['dom']=[]
        result,codes=self.check(audit,protocols)
        self.assertFalse(result['valid'])
        self.assertIn('CARD_DOM_PAINT_UNVERIFIED',codes)
        self.assertEqual(result['counts']['browser_cards_verified'],0)

    def test_ack_without_confirmation_event_and_changed_card_are_rejected(self):
        audit,protocols=fixture()
        audit['runs'][0]['presentation_events']=[]
        _,codes=self.check(audit,protocols)
        self.assertIn('CARD_RENDER_ACK_UNVERIFIED',codes)
        audit,protocols=fixture()
        audit['runs'][0]['displays'][0]['guidance']['message']='A nicer rewritten card.'
        _,codes=self.check(audit,protocols)
        self.assertIn('CARD_NOT_EXACT_MODEL_OUTPUT',codes)

    def test_estimates_runtime_changes_preload_and_budget_are_not_successes(self):
        for field,value,code in [('source_duration_ms',600000,'ESTIMATED_SOURCE_TIME_MISREPRESENTED'),
                ('protected_unchanged',False,'PROTECTED_RUNTIME_CHANGED_OR_UNVERIFIED'),
                ('max_requests',0,'REQUEST_CAP_EXCEEDED_OR_UNDECLARED'),
                ('paid_calls',0,'PAID_ATTEMPTS_UNDERCOUNTED'),
                ('mode','AUTHORED_OUTPUT_FIXTURE','NOT_ACTUAL_PARENT_CHILD_MODEL_REPLAY')]:
            with self.subTest(field=field):
                audit,protocols=fixture();audit[field]=value
                result,codes=self.check(audit,protocols)
                self.assertFalse(result['valid']);self.assertIn(code,codes)
        audit,protocols=fixture();audit['runs'][0]['preloaded_turn_count']=2
        _,codes=self.check(audit,protocols)
        self.assertIn('PRELOADED_TRANSCRIPT',codes)

    def test_partial_fixture_cannot_claim_the_complete_published_source(self):
        audit,protocols=fixture()
        audit['runs'][0]['final_transcript']=audit['runs'][0]['final_transcript'][:2]
        result,codes=self.check(audit,protocols)
        self.assertFalse(result['valid']);self.assertIn('SOURCE_TRANSCRIPT_MISMATCH',codes)

    def test_invented_final_event_cannot_be_hidden_by_a_matching_final_export(self):
        audit,protocols=fixture()
        audit['runs'][0]['events'][0]['text']='An invented line.'
        _,codes=self.check(audit,protocols)
        self.assertIn('SOURCE_FINAL_EVENT_CHANGED',codes)


if __name__=='__main__':
    unittest.main()
