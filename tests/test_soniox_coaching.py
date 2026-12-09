"""Synthetic Soniox-to-coach integration; no recognition or pedagogical score."""
from copy import deepcopy
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from io import BytesIO

from src.ede.context import coaching_context
from src.ede.contracts import empty_context_guidance, empty_attentive_guidance, validate_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.transcript_evidence import transcript_evidence
from src.family.repository import Repository
from src.family.service import FamilyService
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_live import Socket, token


class FixtureProvider:
    """Deliberately authored output, used only to test plumbing."""
    max_output_tokens = 2000
    def __init__(self):
        self.snapshots=[]
        self.telemetry=[]
        self.prompt='Authored fixture, not a model response.'

    def request(self,value,*,task,**options):
        if task=='COACHING' and 'guidance_stack' in value:
            result=self.reason(value)
            result.pop('retire_display_id')
            result['stack_updates']=None
            return result
        if task=='RELEVANCE_CHECK':
            return dict(state_version=value['state_version'],verdict='KEEP',
                evidence_turn_ids=[value['latest_turn_id']],reason='Authored applicability fixture.')
        assert task=='NUDGE_REVIEW'
        response=deepcopy(value['original_draft'])
        response['state_version']=value['state_version']
        result=dict(state_version=value['state_version'],verdict='KEEP',
            interaction=dict(demonstrated=None,intended=None,unresolved=None),wait_basis=None,
            contribution=dict(already_available='Authored fixture context.',
                addition='Authored test contribution, not a semantic judgment.',
                message_excerpt=response['guidance']['message'],child_work_remaining='Fixture inquiry.'),
            evidence_turn_ids=[value['current_context']['latest_turn_id']],alternative=None,
            reason='Authored test approval, not educational validation.',response=response)
        if 'guidance' in options['output_schema']['properties']:
            from tests.test_deep_nudges import compact_selection
            return compact_selection(result)
        return result

    def reason(self, snapshot):
        self.snapshots.append(deepcopy(snapshot))
        result=dict(**empty_attentive_guidance(snapshot), speaker_assignments=[])
        turns=snapshot['session_evidence']
        for turn in turns:
            if turn['speaker']=='OTHER':
                result['speaker_assignments'].append(dict(turn_id=turn['turn_id'],speaker_id=turn['speaker_id'],
                    role='PARENT' if turn['speaker_id'].endswith(':0') else 'CHILD',confidence='HIGH'))
        if not result['speaker_assignments'] and len(turns)>=2:
            result['guidance']=dict(message='What would change your mind?',
                evidence_turn_ids=[turns[-1]['turn_id']],confidence='MEDIUM')
            result['learning_update']=dict(plan=dict(
                opportunity='Examine a fairness criterion.',intended_child_action='Name a counterexample.',
                evidence_turn_ids=[turns[-1]['turn_id']]),review=None)
        return result

    def check_connection(self):
        return dict(enabled=True,code='INJECTED_TEST_CONNECTION',message='Synthetic connection check.')


def fixture_reasoner():
    # Historical immediate-delivery checks keep their explicit timing contract.
    # The scheduled mode has a separate integration check below.
    reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False,context_enabled=True,delivery_interval_ms=0)
    reasoner.provider=FixtureProvider()
    return reasoner


class SonioxCoachingTests(unittest.TestCase):
    def setUp(self):
        self.repo=Repository('sqlite:///:memory:',initialize=True)
        self.addCleanup(self.repo.close)
        self.speech=SonioxLiveSpeech(allow_paid_api=True,key='fixture-not-a-key',audio_enabled=True,
            connector=lambda *a,**k:Socket())
        self.speech.verified=True
        self.reasoner=fixture_reasoner()
        self.app=FamilyService(self.repo,'test',transcribe=self.speech,reasoner=self.reasoner,recording_test=True)
        self.addCleanup(self.app.close)
        self.rehearsal=self.app.rehearsal

    def begin(self, coaching=True, *, compact_response=False):
        row=self.rehearsal.begin_context(dict(input_kind='ADULT_AUDIO',adult_script_consent=True,
            share_recording_transcript=coaching))
        self.sid=row['session_id']
        self.rehearsal.start_stream(self.sid,'stream','AUTO',compact_response=compact_response)
        self.rehearsal.live.accept(bytearray(64000))
        # Test clock advances past the synthetic audio, not a latency measurement.
        self.rehearsal.started-=2
        return row

    def feed(self, *, partial=False, score=.97):
        words=[token('What do you think?','1',0,300,not partial),token(' It has to be fair.','2',350,700,not partial)]
        for word in words:word['confidence']=score
        if not partial:words.append(dict(text='<end>',is_final=True))
        self.rehearsal.live.messages.put(dict(tokens=words))
        self.rehearsal.poll_stream()

    def settle(self):
        deadline=monotonic()+3
        while monotonic()<deadline:
            self.rehearsal.view(self.sid)
            jobs=self.rehearsal.coaching_jobs
            if not jobs or (not jobs.future and not jobs.pending):return
            sleep(.01)
        self.fail('Synthetic coaching job did not settle')

    def test_final_native_words_roles_card_render_and_export(self):
        self.begin();self.feed();self.settle()
        engine=self.rehearsal.engine
        self.assertEqual([t['speaker'] for t in engine.state.turns.values()],['PARENT','CHILD'])
        self.assertTrue(all(t['asr_confidence'] is None and t['speaker_confidence'] is None for t in engine.state.turns.values()))
        card=engine.state.active_card
        self.assertIsNotNone(card)
        self.assertEqual(card['delivery_status'],'ISSUED')
        self.rehearsal.acknowledge_render(self.sid,card['display_id'],'BROWSER')
        self.assertEqual(engine.state.display_history[-1]['delivery_status'],'RENDER_CONFIRMED')
        self.rehearsal.finish_stream(self.sid,'stream');self.settle()
        export=self.rehearsal.export_recording(self.sid)
        self.assertFalse(export['coaching']['pending'])
        self.assertEqual(export['coaching']['displays'][-1]['delivery_status'],'RENDER_CONFIRMED')
        self.assertTrue(export['coaching']['speaker_attributions'])
        self.assertEqual(export['coaching']['learning_history'][0]['plan']['intended_child_action'],'Name a counterexample.')
        self.assertEqual(export['coaching']['learning_history'][0]['reviews'],[])
        self.assertNotIn('_seen_turn_ids',export['coaching']['learning_history'][0])
        self.assertFalse(export['raw_audio_included'])
        self.assertFalse(self.repo.status('test')['consent'])
        with self.assertRaisesRegex(ValueError,'CONTEXT_CONSENT_REQUIRED'):self.repo.listing('test')
        projected=coaching_context(engine.state.snapshot(self.rehearsal.now()))
        self.assertTrue(projected['session_evidence'][0]['transcription_evidence']['eligible'])
        self.assertTrue(projected['parent_voice']['examples'])

    def test_transcription_only_never_calls_model_or_enables_trial_policy(self):
        self.begin(False);self.feed();self.settle()
        self.assertEqual(self.reasoner.provider.snapshots,[])
        self.assertFalse(self.rehearsal.engine.state.controls['soniox_native_confidence_trial'])
        self.assertIsNone(self.rehearsal.engine.state.active_card)

    def test_compact_audio_acknowledgement_announces_presentation_without_bypassing_view(self):
        self.begin(compact_response=True)
        self.feed()
        self.settle()
        state = self.rehearsal.engine.state
        self.assertIsNotNone(state.active_card)
        response = self.rehearsal.stream_chunk(self.sid, 'stream', 0, bytearray(6400))
        self.assertEqual(set(response), {'stream', 'presentation_revision', 'transcription_ms'})
        self.assertEqual(response['presentation_revision'], state.presentation_revision)
        self.assertEqual(state.active_card['delivery_status'], 'ISSUED')

    def test_recording_can_request_a_finished_review_without_live_coaching(self):
        row = self.rehearsal.begin_context(dict(input_kind='ADULT_AUDIO', adult_script_consent=True,
                                               share_session_review=True))
        self.sid = row['session_id']
        self.assertTrue(row['session_review_available'])
        self.assertIsNone(self.rehearsal.coaching_jobs)
        self.rehearsal.start_stream(self.sid, 'stream', 'AUTO')
        self.rehearsal.live.accept(bytearray(64000))
        self.rehearsal.started -= 2
        self.feed()
        self.rehearsal.finish_stream(self.sid, 'stream')
        self.rehearsal.control(self.sid, 'end')
        requests = []

        def review(packet, *, task, **kwargs):
            requests.append(task)
            turns = packet['transcript']
            self.assertEqual([turn['text'] for turn in turns], ['What do you think?', 'It has to be fair.'])
            return dict(state_version=packet['state_version'], keep_doing=None, revisit=None,
                        try_next_time=dict(message='Ask them to name a rule they would use.',
                                           evidence_turn_ids=[turns[-1]['turn_id']]))

        self.reasoner.provider.request = review
        self.assertEqual(self.reasoner.provider.snapshots, [])
        self.rehearsal.session_review(self.sid)
        future = self.rehearsal.review.get('future')
        if future:
            future.result(timeout=2)
        self.assertEqual(self.rehearsal.session_review(self.sid)['status'], 'READY')
        self.assertEqual(requests, ['SESSION_REVIEW'])
        self.assertFalse(self.rehearsal.export_recording(self.sid)['raw_audio_included'])

    def test_health_distinguishes_blocked_speech_from_deliberate_silence(self):
        self.begin();self.feed(score=.3);self.settle()
        with patch.object(self.rehearsal.engine.state, 'snapshot',
                          side_effect=AssertionError('Health counters do not need a model snapshot')):
            health=self.rehearsal.view(self.sid)['coaching_health']
        self.assertEqual(health['stage'],'TRANSCRIPT_BLOCKED')
        self.assertEqual(health['model_requests'],0)
        self.assertEqual(health['eligible_turns'],0)
        self.assertEqual(health['transcript_gate'],'NATIVE_CONFIDENCE_BELOW_TRIAL_GATE')
        self.assertNotIn('text',health)

    def test_health_preserves_text_free_last_result_and_withdrawal_clears_it(self):
        self.begin();self.feed();self.settle()
        engine=self.rehearsal.engine
        self.rehearsal.acknowledge_render(self.sid,engine.state.active_card['display_id'],'BROWSER')
        health=self.rehearsal.view(self.sid)['coaching_health']
        self.assertEqual(health['stage'],'DISPLAYED')
        self.assertEqual(health['cards_displayed'],1)
        self.rehearsal.control(self.sid,'end')
        previous=self.rehearsal.coaching_health()
        self.assertTrue(previous['previous_session'])
        self.assertEqual(previous['cards_displayed'],1)
        self.assertNotIn('What would change your mind?',str(previous))
        self.assertNotIn('It has to be fair.',str(previous))
        self.rehearsal.forget()
        self.assertEqual(self.rehearsal.coaching_health()['stage'],'NOT_STARTED')

    def test_health_separates_creation_costs_and_model_errors(self):
        self.reasoner.provider.calls=3
        self.reasoner.provider.telemetry=[dict(task='SESSION_CREATION',status='completed')]
        self.begin()
        self.reasoner.provider.calls=4
        self.reasoner.provider.telemetry.append(dict(task='COACHING',error='PROVIDER_HTTP_429'))
        self.rehearsal.engine.state.decisions.append(dict(decision='SUPPRESS',reason_codes=['PROVIDER_ERROR'],error='PROVIDER_HTTP_429'))
        health=self.rehearsal.coaching_health()
        self.assertEqual(health['stage'],'ERROR')
        self.assertEqual(health['model_requests'],1)
        self.assertEqual(health['model_responses'],0)
        self.assertEqual(health['model_errors'],1)

    def test_partials_never_trigger_model_and_low_finals_stay_blocked(self):
        self.begin();self.feed(partial=True);self.settle()
        self.assertEqual(self.reasoner.provider.snapshots,[])
        self.feed(score=.3);self.settle()
        self.assertEqual(self.reasoner.provider.snapshots,[])
        view=self.rehearsal.view(self.sid)
        self.assertFalse(view['status']['transcription_evidence']['eligible'])
        self.assertEqual(view['status']['reason_codes'],['UNCERTAIN_TRANSCRIPT_OR_SPEAKER'])

    def test_single_unassigned_voice_waits_for_opening_exchange_without_model_call(self):
        self.begin()
        self.rehearsal.live.messages.put(dict(tokens=[token('What do you think?','1',0,300,True),dict(text='<end>',is_final=True)]))
        self.rehearsal.poll_stream();self.settle()
        self.assertEqual(self.reasoner.provider.snapshots,[])
        self.assertEqual(self.rehearsal.coaching_health()['stage'],'ROLES_PENDING')
        self.rehearsal.live.messages.put(dict(tokens=[token('It has to be fair.','2',350,700,True),dict(text='<end>',is_final=True)]))
        self.rehearsal.poll_stream();self.settle()
        self.assertEqual(len(self.reasoner.provider.snapshots),2)  # roles, then coaching; no lone-voice request
        self.assertIsNotNone(self.rehearsal.engine.state.active_card)

    def test_source_valid_initial_roles_survive_append_only_new_speech(self):
        self.begin();self.feed()
        # Prepare synchronously before the queued job is pumped.
        snapshot=self.rehearsal.engine.state.snapshot(self.rehearsal.now())
        snapshot['speaker_hypotheses']=self.rehearsal.speakers.public()
        candidate=self.rehearsal.engine.prepare_snapshot(snapshot)
        self.assertTrue(candidate['speaker_assignments'])
        self.rehearsal.live.messages.put(dict(tokens=[token('Here is the pencil.','2',800,1000,True),dict(text='<end>',is_final=True)]))
        self.rehearsal.poll_stream()
        self.assertTrue(self.rehearsal.apply_model_speakers(candidate))
        self.assertTrue(candidate['initial_attribution_survived_new_speech'])
        self.assertEqual([t['speaker'] for t in self.rehearsal.engine.state.turns.values()],['PARENT','CHILD','CHILD'])
        self.assertFalse(self.rehearsal.engine.commit(candidate,self.rehearsal.now()).get('issued',False))

    def test_startup_does_not_wait_indefinitely_for_a_second_native_voice(self):
        self.begin()
        for words,start in [('What do you think?',0),('Let me explain the problem.',400)]:
            self.rehearsal.live.messages.put(dict(tokens=[token(words,'1',start,start+300,True),dict(text='<end>',is_final=True)]))
            self.rehearsal.poll_stream();self.settle()
        self.assertGreaterEqual(len(self.reasoner.provider.snapshots),1)
        self.assertTrue(all(t['speaker']=='PARENT' for t in self.rehearsal.engine.state.turns.values()))

    def test_initial_role_evidence_cannot_survive_a_transcript_correction(self):
        self.begin();self.feed()
        engine=self.rehearsal.engine
        snapshot=engine.state.snapshot(self.rehearsal.now())
        snapshot['speaker_hypotheses']=self.rehearsal.speakers.public()
        candidate=engine.prepare_snapshot(snapshot)
        self.assertTrue(candidate['speaker_assignments'])
        from src.guided_events import event_from_turn
        turn=next(iter(engine.state.turns.values()))
        engine.push(event_from_turn(self.sid,turn,event_id='role-evidence-correction',
            event_type='TRANSCRIPT_CORRECTED',text='I was quoting the other person.',source='PARENT_CORRECTED_TRANSCRIPT'))
        self.assertFalse(self.rehearsal.apply_model_speakers(candidate))
        self.assertTrue(all(t['speaker']=='OTHER' for t in engine.state.turns.values()))

    def test_native_policy_is_explicit_complete_and_does_not_allow_xai(self):
        self.begin();self.feed();self.settle()
        turn=deepcopy(next(iter(self.rehearsal.engine.state.turns.values())))
        self.assertFalse(transcript_evidence(turn)['eligible'])
        self.assertTrue(transcript_evidence(turn,soniox_trial=True)['eligible'])
        for change in (dict(word_timings=[]),dict(source='XAI_STT_STREAM'),dict(transcript_status='PARTIAL')):
            self.assertFalse(transcript_evidence({**turn,**change},soniox_trial=True)['eligible'])
        for confidence in (None,float('nan'),.2):
            altered=deepcopy(turn);altered['word_timings'][0]['confidence']=confidence
            self.assertFalse(transcript_evidence(altered,soniox_trial=True)['eligible'])
        altered=deepcopy(turn);altered['word_timings'][0]['text']='different'
        self.assertFalse(transcript_evidence(altered,soniox_trial=True)['eligible'])

    def test_evidence_validation_and_correction_invalidates_card(self):
        self.begin();self.feed();self.settle()
        engine=self.rehearsal.engine
        snapshot=engine.state.snapshot(self.rehearsal.now())
        output=empty_context_guidance(snapshot)
        output['guidance']=deepcopy(engine.state.active_card['guidance'])
        validate_guidance(output,snapshot)
        snapshot['controls']['soniox_native_confidence_trial']=False
        with self.assertRaisesRegex(ValueError,'UNMEASURED_TRANSCRIPT'):validate_guidance(output,snapshot)
        turn=list(engine.state.turns.values())[-1]
        from src.guided_events import event_from_turn
        self.rehearsal.ingest(self.sid,event_from_turn(self.sid,turn,event_id='correction',
            event_type='TRANSCRIPT_CORRECTED',text='No, it does not have to be fair.',source='PARENT_CORRECTED_TRANSCRIPT'))
        self.assertIsNone(engine.state.active_card)
        self.assertTrue(engine.state.display_history[-1]['invalidated'])

    def test_low_role_guess_waits_and_native_voice_id_cannot_be_reassigned(self):
        self.begin();self.feed();self.settle()
        snapshot=self.rehearsal.engine.state.snapshot(self.rehearsal.now())
        snapshot['speaker_hypotheses']=self.rehearsal.speakers.public()
        turn=snapshot['session_evidence'][0];turn['speaker']='OTHER'
        output=empty_attentive_guidance(snapshot)
        assignment=dict(turn_id=turn['turn_id'],speaker_id=turn['speaker_id'],role='PARENT',confidence='LOW')
        output['speaker_assignments']=[assignment]
        self.reasoner.provider.reason=lambda _:deepcopy(output)
        self.reasoner.reason(snapshot)
        self.assertEqual(self.reasoner.speaker_assignments,[])
        assignment['confidence']='HIGH'
        assignment['speaker_id']=snapshot['session_evidence'][1]['speaker_id']
        with self.assertRaisesRegex(ValueError,'NATIVE_SPEAKER_ID_REASSIGNMENT'):self.reasoner.reason(snapshot)

    def test_paced_delivery_keeps_fast_soniox_role_startup(self):
        self.reasoner.delivery_interval_ms=20000
        self.begin();self.feed();self.settle()
        engine=self.rehearsal.engine;jobs=self.rehearsal.coaching_jobs
        self.assertEqual([t['speaker'] for t in engine.state.turns.values()],['PARENT','CHILD'])
        self.assertEqual(len(self.reasoner.provider.snapshots),2)
        self.assertIsNotNone(engine.state.active_card)
        self.assertLess(engine.state.active_card['issued_at_ms'], jobs.cadence.slots[0]['due_at_ms'])
        self.assertIsNone(jobs.ready_candidate)
        did=engine.state.active_card['display_id']
        self.rehearsal.acknowledge_render(self.sid,did,'BROWSER')
        self.rehearsal.view(self.sid)
        self.assertEqual(jobs.cadence.slots[0]['status'],'DISPLAYED')

    def test_compact_role_request_preserves_normal_generation_and_render_admission(self):
        calls = []
        provider = self.reasoner.provider
        provider.supports_role_attribution = True

        def attribute(packet, *, task, **options):
            calls.append((task, packet))
            self.assertEqual(task, 'SPEAKER_ATTRIBUTION')
            self.assertNotIn('learning_history', packet)
            self.assertNotIn('active_guidance', packet)
            self.assertTrue(all(turn['speaker'] is None for turn in packet['session_evidence']))
            self.assertTrue(all(profile['role'] is None for profile in packet['speaker_hypotheses']['profiles']))
            return dict(state_version=packet['state_version'], speaker_assignments=[
                dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'],
                     role='PARENT' if turn['speaker_id'].endswith(':0') else 'CHILD', confidence='HIGH')
                for turn in packet['session_evidence']])

        provider.request = attribute
        self.begin()
        self.feed()
        self.settle()
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(provider.snapshots), 1)
        self.assertEqual([turn['speaker'] for turn in self.rehearsal.engine.state.turns.values()], ['PARENT', 'CHILD'])
        self.assertEqual(self.rehearsal.engine.state.active_card['delivery_status'], 'ISSUED')

    def test_role_only_reply_with_optional_plan_and_background_ledger(self):
        from tests.test_live_inquiry_routes import ROUTES

        self.reasoner.reference_delivery = self.reasoner.replacement_enabled = True
        self.reasoner.durable_guidance = True
        self.reasoner.delivery_interval_ms = 20000
        self.reasoner.provider.supports_role_attribution = True
        self.begin()
        self.feed()
        engine = self.rehearsal.engine

        def assign(packet, *, task, **options):
            self.assertEqual(task, 'SPEAKER_ATTRIBUTION')
            return dict(state_version=packet['state_version'], opening_question=None, speaker_assignments=[
                dict(turn_id=t['turn_id'], speaker_id=t['speaker_id'],
                     role='PARENT' if i == 0 else 'CHILD', confidence='HIGH')
                for i, t in enumerate(packet['session_evidence'])])

        with patch.object(self.reasoner.provider, 'request', side_effect=assign):
            engine.controls(context_consent_active=True)
            for planned in (False, True):
                engine.state.session_brief = {'inquiry_routes': deepcopy(ROUTES)} if planned else {}
                for ledger in (False, True):
                    with self.subTest(planned=planned, ledger=ledger):
                        snap = engine.state.snapshot(self.rehearsal.now())
                        snap.update(live_ledger=ledger, delivery_policy={'cadence_is_target': True},
                                    speaker_hypotheses=self.rehearsal.speakers.public())
                        self.assertEqual(bool(self.reasoner.build_context(snap).get('inquiry_routes')), planned)
                        candidate = engine.prepare_snapshot(snap)
                        self.assertIsNone(candidate['error'], candidate['validation_error'])
                        self.assertEqual([s['role'] for s in candidate['speaker_assignments']], ['PARENT', 'CHILD'])
                        self.assertIsNone(candidate['reasoning']['guidance'])

    def test_compact_role_response_preserves_uncertainty_identity_and_version_checks(self):
        self.begin(False)
        self.feed()
        snapshot = self.rehearsal.engine.state.snapshot(self.rehearsal.now())
        snapshot['controls']['soniox_native_confidence_trial'] = True
        snapshot['speaker_hypotheses'] = self.rehearsal.speakers.public()
        provider = self.reasoner.provider
        provider.supports_role_attribution = True
        turn = snapshot['session_evidence'][0]
        assignment = dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'], role='PARENT', confidence='LOW')
        response = dict(state_version=snapshot['state_version'], speaker_assignments=[assignment])
        provider.request = lambda *_args, **_kwargs: deepcopy(response)
        self.assertIsNone(self.reasoner.reason(snapshot)['guidance'])
        self.assertEqual(self.reasoner.speaker_assignments, [])
        assignment['confidence'] = 'HIGH'
        assignment['speaker_id'] = snapshot['session_evidence'][1]['speaker_id']
        with self.assertRaisesRegex(ValueError, 'NATIVE_SPEAKER_ID_REASSIGNMENT'):
            self.reasoner.reason(snapshot)
        response['state_version'] += 1
        with self.assertRaisesRegex(ValueError, 'SPEAKER_ATTRIBUTION_VERSION_MISMATCH'):
            self.reasoner.reason(snapshot)

    def test_paced_opening_prepares_question_from_unassigned_words_and_reuses_it_in_coaching(self):
        from src.ede.guided_reasoner import OPENING_ROLE_SCHEMA
        self.reasoner.delivery_interval_ms = 20000
        provider = self.reasoner.provider
        provider.supports_role_attribution = True
        original_request, original_reason = provider.request, provider.reason
        request_kinds, inputs = [], []
        question = 'Would it still be fair if the two people traded places?'

        def generate(packet):
            inputs.append(deepcopy(packet))
            return original_reason(packet)

        def request(packet, *, task, **options):
            request_kinds.append(task)
            if task != 'SPEAKER_ATTRIBUTION':
                return original_request(packet, task=task, **options)
            self.assertEqual(options['output_schema'], OPENING_ROLE_SCHEMA)
            turns = packet['session_evidence']
            self.assertTrue(all(t['speaker'] is None for t in turns))
            self.assertIsNone(self.rehearsal.engine.state.active_card)
            return dict(state_version=packet['state_version'],
                opening_question=dict(question=question, evidence_turn_ids=[turns[-1]['turn_id']]),
                speaker_assignments=[dict(turn_id=t['turn_id'], speaker_id=t['speaker_id'],
                    role=role, confidence='HIGH') for t, role in zip(turns, ('PARENT', 'CHILD'))])

        provider.reason, provider.request = generate, request
        self.begin()
        self.feed()
        self.settle()
        self.assertEqual(request_kinds.count('SPEAKER_ATTRIBUTION'), 1)
        self.assertEqual(len(inputs), 1)
        turn = inputs[0]['session_evidence'][-1]
        self.assertEqual(turn['speaker'], 'CHILD')
        record, = inputs[0]['prepared_opportunities']
        self.assertEqual(record['opening_question'], dict(question=question, evidence_turn_ids=[turn['turn_id']]))
        self.assertIsNone(record['unshown_draft'])
        self.assertNotEqual(self.rehearsal.engine.state.active_card['guidance']['message'], question)

    def test_opening_preparation_requires_valid_evidence_and_cannot_issue_a_card_or_survive_correction(self):
        from src.ede.guided_reasoner import GuidedReasoner
        from src.guided_events import event_from_turn
        self.begin(False)
        self.feed()
        engine = self.rehearsal.engine
        snap = engine.state.snapshot(self.rehearsal.now())
        turn = snap['session_evidence'][-1]
        draft = dict(question='Would swapping places change the result?', evidence_turn_ids=[turn['turn_id']])
        for invalid in ({**draft, 'evidence_turn_ids': ['missing']}, {**draft, 'question': 'A claim.'}, {}):
            self.assertIsNone(GuidedReasoner._supported_opening(invalid, snap))
        self.assertIsNone(GuidedReasoner._supported_opening(draft, {**snap, 'session_evidence':[
            {**turn, 'word_timings': []}]}))
        self.assertEqual(GuidedReasoner._supported_opening(draft, snap), draft)
        engine.preparation.enabled = True
        engine.preparation.stage_opening_question(draft, snap, based_on=snap['state_version'], created_at=snap['now_ms'])
        self.assertIsNone(engine.preparation.for_check(snap))
        self.assertTrue(engine.preparation.context(snap))
        engine.push(event_from_turn(self.sid, turn, event_id='opening-correction', event_type='TRANSCRIPT_CORRECTED',
            text='Actually fairness is not what I meant.', source='PARENT_CORRECTED_TRANSCRIPT'))
        self.assertEqual(engine.preparation.context(engine.state.snapshot(self.rehearsal.now())), [])
        self.assertIsNone(engine.state.active_card)

        corrected = engine.state.snapshot(self.rehearsal.now())
        engine.preparation.stage_opening_question(draft, corrected, based_on=corrected['state_version'],
                                                  created_at=corrected['now_ms'])
        engine.confirm_discussion_change(turn['turn_id'], self.rehearsal.now())
        self.assertEqual(engine.preparation.context(engine.state.snapshot(self.rehearsal.now())), [])
        engine.preparation.stage_opening_question(draft, corrected, based_on=corrected['state_version'],
                                                  created_at=corrected['now_ms'])
        engine.controls(consent_active=False)
        self.assertEqual(engine.preparation.context(engine.state.snapshot(self.rehearsal.now())), [])

    def test_unresolved_opening_question_stays_private_until_normal_coaching_gets_the_roles(self):
        self.reasoner.delivery_interval_ms = 20000
        provider = self.reasoner.provider
        provider.supports_role_attribution = True
        original_request = provider.request
        role_calls = []
        question = 'Would picking second change the rule you would choose?'

        def request(packet, *, task, **options):
            if task != 'SPEAKER_ATTRIBUTION':
                return original_request(packet, task=task, **options)
            turns = packet['session_evidence']
            role_calls.append(turns)
            if len(role_calls) == 1:
                return dict(state_version=packet['state_version'], speaker_assignments=[],
                            opening_question=dict(question=question, evidence_turn_ids=[turns[-1]['turn_id']]))
            return dict(state_version=packet['state_version'], opening_question=None,
                        speaker_assignments=[dict(turn_id=t['turn_id'], speaker_id=t['speaker_id'],
                            role=role, confidence='HIGH') for t, role in zip(turns, ('PARENT','CHILD'))])

        provider.request = request
        self.begin()
        self.feed()
        self.settle()
        engine = self.rehearsal.engine
        self.assertIsNone(engine.state.active_card)
        entry, = engine.preparation.context(engine.state.snapshot(self.rehearsal.now()))
        self.assertEqual(entry['opening_question']['question'], question)
        self.rehearsal.live.messages.put(dict(tokens=[token('What if I always get picked last?', '2', 900, 1500, True),
                                                     dict(text='<end>', is_final=True)]))
        self.rehearsal.poll_stream()
        self.settle()
        self.assertEqual(len(role_calls), 2)
        packet, = provider.snapshots
        entry, = packet['prepared_opportunities']
        self.assertEqual(entry['opening_question']['question'], question)
        self.assertIsNotNone(engine.state.active_card)

    def test_compact_role_uncertainty_does_not_manufacture_a_card(self):
        self.reasoner.provider.supports_role_attribution = True
        self.reasoner.provider.request = lambda packet, **_: dict(
            state_version=packet['state_version'], speaker_assignments=[])
        self.begin()
        self.feed()
        self.settle()
        self.assertIsNone(self.rehearsal.engine.state.active_card)
        self.assertEqual([turn['speaker'] for turn in self.rehearsal.engine.state.turns.values()], ['OTHER', 'OTHER'])

    def test_health_counts_role_and_scope_responses_in_the_shared_model_budget(self):
        self.begin()
        self.reasoner.provider.telemetry.extend([
            dict(task='SPEAKER_ATTRIBUTION', status='completed'),
            dict(task='DISCUSSION_SCOPE', status='completed')])
        self.reasoner.provider.calls = 2
        health = self.rehearsal.coaching_health()
        self.assertEqual(health['model_requests'], 2)
        self.assertEqual(health['model_responses'], 2)

    def test_role_projection_keeps_corrected_and_model_confirmed_other_roles(self):
        context = dict(state_version=5, session_evidence=[
            dict(turn_id='manual', speaker_id='a', speaker='OTHER', role_source='PARENT_CORRECTION', text='A visitor.'),
            dict(turn_id='model', speaker_id='b', speaker='OTHER', role_source='PROVIDER', text='A visitor.'),
            dict(turn_id='native', speaker_id='c', speaker='OTHER', role_source='PROVIDER', text='What should I try?')],
            speaker_hypotheses=dict(profiles=[dict(speaker_id=s, role='OTHER') for s in ('a', 'b', 'c')],
                context_attributions=[dict(speaker_id='b', role='OTHER', confidence='HIGH')]))
        original = deepcopy(context)
        packet = self.reasoner.role_context(context)
        self.assertEqual([turn['speaker'] for turn in packet['session_evidence']], ['OTHER', 'OTHER', None])
        self.assertEqual([profile['role'] for profile in packet['speaker_hypotheses']['profiles']], ['OTHER', 'OTHER', None])
        self.assertEqual(context, original)

    def test_new_voice_stays_unassigned_in_coaching_after_facilitator_is_known(self):
        self.begin(False)
        self.feed()
        snapshot = self.rehearsal.engine.state.snapshot(self.rehearsal.now())
        snapshot['controls']['soniox_native_confidence_trial'] = True
        snapshot['session_evidence'][0]['speaker'] = 'PARENT'
        snapshot['speaker_hypotheses'] = self.rehearsal.speakers.public()
        original = deepcopy(snapshot)
        packets = []
        self.reasoner.provider.supports_role_attribution = True

        def reason(packet):
            packets.append(packet)
            return dict(empty_attentive_guidance(snapshot), speaker_assignments=[])

        self.reasoner.provider.reason = reason
        self.reasoner.reason(snapshot)
        self.assertEqual(len(packets), 1)
        turns = packets[0]['session_evidence']
        self.assertEqual([turn['speaker'] for turn in turns], ['PARENT', None])
        self.assertEqual(turns[1]['role_source'], 'UNASSIGNED')
        self.assertEqual(turns[1]['text'], original['session_evidence'][1]['text'])
        self.assertEqual(turns[1]['transcript_version'], original['session_evidence'][1]['transcript_version'])
        self.assertEqual(turns[1]['transcript_status'], 'FINAL')
        self.assertTrue(turns[1]['transcription_evidence']['eligible'])
        self.assertEqual(snapshot, original)

    def test_connection_check_does_not_send_key_or_claim_model_access(self):
        from src.ede.reasoner import OpenAIReasoner
        provider=OpenAIReasoner.__new__(OpenAIReasoner)
        for code,enabled in ((401,True),(405,True),(403,False),(500,False)):
            with patch('src.ede.reasoner.urlopen',side_effect=HTTPError('https://api.openai.com/v1/models',code,'fixture',{},BytesIO())) as request:
                result=provider.check_connection()
                self.assertEqual(result['enabled'],enabled)
                self.assertFalse(request.call_args.args[0].has_header('Authorization'))
                self.assertIsNone(request.call_args.args[0].data)
                if enabled:self.assertEqual(result['code'],'NETWORK_REACHABLE_NOT_MODEL_VALIDATED')
        with patch('src.ede.reasoner.urlopen',side_effect=URLError(ConnectionResetError())):
            self.assertEqual(provider.check_connection()['code'],'COACH_CONNECTION_FAILED')


if __name__=='__main__':unittest.main()
