"""Verify that a controlled replay cannot silently change or reveal input."""
from copy import deepcopy
import unittest
from evaluations.speech_pilot.fixed_coach import verify_inputs,SESSION_ID


class FixedCoachInputTests(unittest.TestCase):
    def setup_inputs(self):
        event=dict(schema_version='guided.turn.v1',session_id=SESSION_ID,event_id='e1',
            event_type='TRANSCRIPT_FINAL',turn_id='t1',transcript_version=1,
            text='Why?',speaker='CHILD',speaker_id='voice1',role_source='PROVIDER',
            source='SONIOX_STT_RT_V6',input_kind='ADULT_AUDIO',timing_source='STREAM_SAMPLE_CLOCK',
            start_ms=100,end_ms=300,asr_confidence=None,speaker_confidence=None,overlap_ms=None,
            word_timings=[dict(text='Why',start_ms=100,end_ms=300,confidence=.93)])
        fixed=dict(events=[dict(at_ms=500,event=event)],events_sha256='fixed',roles_sha256='roles')
        ingested=deepcopy(event)
        ingested.update(start_ms=1100,end_ms=1300,received_at_ms=1501,state_version=4)
        ingested['word_timings'][0].update(start_ms=1100,end_ms=1300)
        audit=dict(requests=[dict(at_ms=1502,input=dict(session_evidence=[deepcopy(event)]))])
        return fixed,dict(events=[ingested]),audit

    def test_actual_ingested_events_match_including_word_confidence_and_roles(self):
        fixed,exported,audit=self.setup_inputs()
        original=deepcopy((fixed,exported,audit))
        result=verify_inputs(fixed,exported,audit,1000)
        self.assertEqual(result['exact_event_count'],1)
        self.assertEqual(result['future_text_leaks'],0)
        self.assertEqual((fixed,exported,audit),original)

    def test_dropped_or_modified_ingestion_is_rejected(self):
        for mutation in ('drop','role','confidence','text'):
            with self.subTest(mutation=mutation):
                fixed,exported,audit=self.setup_inputs()
                if mutation=='drop':exported['events']=[]
                elif mutation=='role':exported['events'][0]['speaker']='PARENT'
                elif mutation=='confidence':exported['events'][0]['word_timings'][0]['confidence']=.99
                else:exported['events'][0]['text']='Different words.'
                with self.assertRaises(ValueError):verify_inputs(fixed,exported,audit,1000)

    def test_future_transcript_in_model_input_is_rejected(self):
        fixed,exported,audit=self.setup_inputs()
        audit['requests'][0]['at_ms']=1499
        with self.assertRaisesRegex(ValueError,'Future transcript'):
            verify_inputs(fixed,exported,audit,1000)

    def test_role_or_version_changes_only_in_model_input_are_rejected(self):
        for field,value in (('speaker','PARENT'),('transcript_version',2),('text','Not the source.')):
            with self.subTest(field=field):
                fixed,exported,audit=self.setup_inputs()
                audit['requests'][0]['input']['session_evidence'][0][field]=value
                with self.assertRaisesRegex(ValueError,'Model input differs'):
                    verify_inputs(fixed,exported,audit,1000)


if __name__=='__main__':
    unittest.main()
