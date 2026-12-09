"""Published-role and replay-clock plumbing, never model or family outcomes."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluations.coaching_loop import authentic
from src.guided_events import validate_event
from src.ede.discussion_scope import validate_scope


def published_fixture():
    return dict(id='offline-published-fixture',topic='A family question',
        source=dict(tag='PUBLISHED_PARENT_CHILD_TEXT_REPLAY',
                    setting='PARENT_CHILD',url='https://example.invalid/source'),
        rights=dict(license='CC-BY-4.0',cleared_for_this_replay=True),
        role_mapping={'Father':'PARENT','Daughter':'CHILD'},
        source_timing='NOT_PROVIDED_ESTIMATED_REPLAY',
        sample_scope='SHORT_PUBLISHED_EXCERPT_DIAGNOSTIC',
        source_duration_ms=12000,
        source_turns=[dict(role='Father',text='  What  could this mean?',start_ms=0,end_ms=6000),
                      dict(role='Daughter',text='um, xxx—no,  I meant THAT.  ',start_ms=5000,end_ms=12000)])


class AuthenticParentChildTests(unittest.TestCase):
    def test_offline_provider_supports_scope_without_a_latest_turn_field(self):
        provider=authentic.PublishedFixtureProvider(
            prompt_path=Path('src/ede/paced_coaching_prompt.txt'),output_schema={})
        packet=dict(state_version=4,previous_turns=[dict(turn_id='t1')],
                    new_turns=[dict(turn_id='t2')],candidate_message=None,active_message=None)
        result=provider.request(packet,task='DISCUSSION_SCOPE')
        validate_scope(result,packet)
        self.assertEqual(result,dict(state_version=4,changed_at_turn_id=None,recap_turn_id=None))
        self.assertEqual(provider.calls,1)
        self.assertEqual(provider.model,'AUTHORED_FIXTURE_NOT_AI')

    def test_source_roles_and_literal_words_reach_events_without_cleaning(self):
        protocol=published_fixture()
        before=deepcopy(protocol)
        rows=authentic.transcript_schedule(protocol,'s',20000)
        prior={}
        for at,event in rows:
            source=protocol['source_turns'][int(event['turn_id'][1:])-1]
            validate_event(event,'s',prior.get(event['turn_id']))
            prior[event['turn_id']]={**event,'transcript_status':
                'PARTIAL' if event['event_type']=='TRANSCRIPT_PARTIAL' else 'FINAL'}
            self.assertTrue(source['text'].startswith(event['text']))
            self.assertLessEqual(event['end_ms'],at)
            self.assertIsNone(event['asr_confidence'])
            self.assertIsNone(event['speaker_confidence'])
            self.assertEqual(event['source'],'PUBLISHED_PARENT_CHILD_TEXT_REPLAY')
        self.assertEqual(protocol,before)
        self.assertEqual(prior['t1']['text'],protocol['source_turns'][0]['text'])
        self.assertEqual(prior['t2']['text'],protocol['source_turns'][1]['text'])
        self.assertEqual((prior['t1']['speaker'],prior['t2']['speaker']),('PARENT','CHILD'))
        self.assertEqual((prior['t1']['speaker_id'],prior['t2']['speaker_id']),
                         ('source-father','source-daughter'))

    def test_native_identity_and_original_label_are_not_overwritten(self):
        protocol=published_fixture()
        protocol['source_turns'][1]['speaker_id']='published-child-02'
        finals=[event for _,event in authentic.transcript_schedule(protocol,'s',0)
                if event['event_type']=='TRANSCRIPT_FINAL']
        self.assertEqual(finals[1]['speaker_id'],'published-child-02')
        metadata=authentic.source_metadata(protocol)
        self.assertEqual(metadata['original_speaker_labels'],['Father','Daughter'])
        self.assertEqual(metadata['source'],protocol['source'])
        self.assertEqual(metadata['role_mapping'],protocol['role_mapping'])

    def test_unknown_role_is_not_guessed_from_parental_label_or_turn_order(self):
        protocol=published_fixture()
        del protocol['role_mapping']['Daughter']
        with self.assertRaisesRegex(ValueError,'SOURCE_ROLE_MAPPING'):
            authentic.transcript_schedule(protocol,'s',0)

    def test_legacy_tutor_student_default_and_descriptive_mapping_stay_compatible(self):
        for mapping in (None,dict(Tutor='PARENT adult-facilitator interface slot only',
                                  Student='CHILD learner interface slot only')):
            protocol=dict(source_duration_ms=600000,source_turns=[
                dict(role='Tutor',text='A question?',start_ms=0,end_ms=1000),
                dict(role='Student',text='A possibility.',start_ms=1000,end_ms=2000)])
            if mapping:protocol['role_mapping']=mapping
            finals=[event for _,event in authentic.transcript_schedule(protocol,'s',0)
                    if event['event_type']=='TRANSCRIPT_FINAL']
            self.assertEqual([event['speaker'] for event in finals],['PARENT','CHILD'])
            self.assertEqual([event['source'] for event in finals],
                             ['TUTORMOMENTS_PUBLISHED_TEXT_REPLAY']*2)

    def test_estimated_duration_is_not_reported_as_source_recording_duration(self):
        protocol=published_fixture()
        metadata=authentic.source_metadata(protocol)
        self.assertIsNone(metadata['source_duration_ms'])
        self.assertEqual(metadata['replay_duration_ms'],12000)
        self.assertEqual(metadata['timing_basis'],'REPLAY_ESTIMATE_EXPLICIT')
        self.assertEqual(metadata['source_duration_status'],'NOT_ESTABLISHED_FROM_TRANSCRIPT')
        self.assertFalse(metadata['asr_test'])
        self.assertEqual(metadata['word_arrivals'],'ESTIMATED')

    def test_short_sample_requires_both_diagnostic_scope_and_explicit_estimated_clock(self):
        for missing in ('sample_scope','source_timing'):
            protocol=published_fixture();protocol.pop(missing)
            with TemporaryDirectory() as directory:
                path=Path(directory)/'case.json';path.write_text(json.dumps(protocol),encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'SOURCE_UNDER_TEN_MINUTES'):
                    authentic.run(path,Path(directory)/'result',paid=True,max_requests=1)
        protocol=published_fixture()
        with TemporaryDirectory() as directory:
            path=Path(directory)/'case.json';path.write_text(json.dumps(protocol),encoding='utf-8')
            with patch.object(authentic,'GuidedReasoner',side_effect=RuntimeError('OFFLINE_PREFLIGHT_END')) as provider:
                with self.assertRaisesRegex(RuntimeError,'OFFLINE_PREFLIGHT_END'):
                    authentic.run(path,Path(directory)/'result',paid=True,max_requests=1)
                provider.assert_called_once()

    def test_estimated_replay_latency_is_separate_from_actual_speech_end(self):
        guidance=dict(message='An authored timing fixture.',evidence_turn_ids=['t1'])
        row=dict(timing_basis='REPLAY_ESTIMATE_EXPLICIT',scheduled_opportunity_at_ms=0,
            events=[dict(event_id='e1',event_type='TRANSCRIPT_FINAL',turn_id='t1',
                         received_at_ms=1000,end_ms=900)],
            displays=[dict(display_id='d1',rendered_at_ms=7500,issued_at_ms=7200,guidance=guidance)],
            decisions=[dict(display_id='d1',used_candidate_state_version=1)],
            requests=[dict(task='COACHING',input=dict(state_version=1,latest_turn_id='t1'),
                           started_at_ms=2000,completed_at_ms=7000,output=dict(guidance=guidance))],
            dom=[dict(text=guidance['message'],server_dom_ms=7400,frame_ms=7410)],
            feed=[dict(event=dict(event_id='e1'),planned_ms=900,sent_ms=990,during_request=False)],
            presentation_events=[])
        authentic.metrics(row)
        result=row['delivery_metrics'][0]
        self.assertIsNone(result['source_turn_end_to_render_ms'])
        self.assertEqual(result['estimated_replay_end_to_render_ms'],6600)
        self.assertEqual(result['source_final_receipt_to_render_ms'],6500)
        self.assertEqual(result['generation_ms'],5000)
        self.assertEqual(result['review_wait_ms'],1000)


if __name__=='__main__':unittest.main()
