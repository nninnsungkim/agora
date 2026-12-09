"""Offline Korean pilot. Authored WebSocket tokens and model output, no microphone or API."""
import json
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.discussion_scope import explicit_change
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.prepared_cards import active_investigations, MOON_ROUTE
from src.ede.reported_evidence import resolve_source_words
from src.ede.session_review import generate_review, review_input
from src.ede.state import ConversationState
from src.ede.transcript_evidence import transcript_evidence
from src.iphone_experiment import Rehearsal
from src.soniox_live import SETTINGS, SonioxLiveSpeech
from src.speech_errors import SpeechUnavailable
from tests.test_guided_events import event
from tests.test_soniox_live import Socket, token


class KoreanLiveSessionTests(unittest.TestCase):
    def test_session_pins_voice_configuration_and_keeps_original_token_evidence(self):
        sockets = [Socket(), Socket()]
        service = SonioxLiveSpeech(allow_paid_api=True, key='fixture', audio_enabled=True,
                                   connector=lambda *a, **k: sockets.pop(0))
        service.verified = True
        app = Rehearsal(transcribe=service)
        for chosen, expected in [({'language': 'ko'}, 'ko'), ({}, 'en')]:
            sock = sockets[0]
            session = app.begin(True, 'ADULT_AUDIO', '종이 다리', coaching_enabled=False, **chosen)
            sid = session['session_id']
            try:
                stream = app.start_stream(sid, 'mic', 'AUTO')['stream']
                self.assertEqual(session['language'], expected)
                self.assertEqual(json.loads(sock.sent[0]), dict(SETTINGS, language_hints=[expected]))
                self.assertEqual(stream['settings']['language_hints'], [expected])
                self.assertEqual(service.readiness()['settings'], SETTINGS)
                self.assertEqual(app.speech_readiness(expected)['settings'], stream['settings'])
                if expected == 'ko':
                    app.live.accept(bytearray(64000))
                    app.live.messages.put(dict(tokens=[token('접', '1', 0, 100, True),
                        token('어', '1', 100, 200, True), token(' 보자.', '1', 200, 300, True),
                        dict(text='<end>', is_final=True)]))
                    app.poll_stream()
                    view = app.view(sid, include_turns=True)
                    self.assertEqual(view['language'], 'ko')
                    turn = app.engine.state.latest_turn()
                    self.assertEqual(turn['text'], '접어 보자.')
                    self.assertEqual([w['text'] for w in turn['word_timings']], ['접어', '보자'])
                    self.assertTrue(transcript_evidence(turn, soniox_trial=True)['eligible'])
                    self.assertEqual(turn['speaker'], 'OTHER')
                    self.assertFalse(transcript_evidence(turn)['eligible'])
            finally:
                app.control(sid, 'end')

    def test_unavailable_provider_does_not_open_an_english_decoder(self):
        with patch.dict('os.environ', {'SONIOX_API_KEY': ''}):
            unconfigured = SonioxLiveSpeech(key=None, allow_paid_api=True)
        for adapter in (None, object(), unconfigured):
            with self.subTest(adapter=type(adapter).__name__):
                app = Rehearsal(transcribe=adapter)
                sid = app.begin(True, 'ADULT_AUDIO', language='ko', coaching_enabled=False)['session_id']
                try:
                    with patch('src.iphone_experiment.LocalEnglishSpeech') as english:
                        with self.assertRaises(SpeechUnavailable) as error:
                            app.start_stream(sid, 'mic', 'AUTO')
                        english.assert_not_called()
                    self.assertEqual(error.exception.code, 'KOREAN_SONIOX_REQUIRED')
                    self.assertEqual(app.audio_operations[-1]['error_code'], error.exception.code)
                    self.assertEqual(app.audio_operations[-1]['received_bytes'], 0)
                    self.assertIsNone(app.live)
                finally:
                    app.control(sid, 'end')

    def test_live_generation_and_finished_review_request_korean_without_translating_evidence(self):
        state = ConversationState('k', topic='종이 다리', language='ko', stack_enabled=True)
        state.controls['consent_active'] = True
        state.append(event('k', event_type='TRANSCRIPT_FINAL', turn_id='c1', speaker='CHILD',
                           text='접어 보면 어떨까?'))
        snap = state.snapshot(100)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fixture'}):
            reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False)
        message = '종이를 한 번만 접는다면 어느 부분을 접어 보고 싶어?'

        def completed(packet, **options):
            self.assertEqual(packet['language'], 'ko')
            self.assertIn('natural Korean', options['prompt'])
            self.assertNotIn('natural English', options['prompt'])
            self.assertEqual(packet['session_evidence'][0]['text'], '접어 보면 어떨까?')
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            result.update(speaker_assignments=[], stack_updates=None,
                          guidance=dict(message=message, evidence_turn_ids=['c1'], confidence='HIGH'),
                          learning_update=dict(plan=dict(opportunity='접는 위치를 정한다.',
                              intended_child_action='어디를 접을지 정한다.', evidence_turn_ids=['c1']), review=None))
            return result

        with patch.object(reasoner.provider, 'request', side_effect=completed) as request:
            self.assertEqual(reasoner.reason(snap)['guidance']['message'], message)
            self.assertEqual(request.call_count, 1)
        self.assertIn('natural English', reasoner.provider.prompt)

        packet = review_input(state)
        with patch.object(reasoner.provider, 'request', return_value=dict(state_version=state.version,
                keep_doing=None, try_next_time=None, revisit=dict(message=message, evidence_turn_ids=['c1']))) as request:
            sections = generate_review(reasoner.provider, packet)
            self.assertEqual(packet['language'], 'ko')
            self.assertIn('Use plain Korean', request.call_args.kwargs['prompt'])
            self.assertEqual(sections['revisit']['evidence'][0]['text'], '접어 보면 어떨까?')

    def test_explicit_switch_and_literal_attribution_respect_source(self):
        turn = dict(turn_id='p', speaker='PARENT', transcript_status='FINAL',
                    input_kind='SYNTHETIC_TEXT', text='다른 방법도 있을까?')
        self.assertIsNone(explicit_change(turn, subject_switch_only=True))
        self.assertEqual(explicit_change(dict(turn, text='이제 다른 얘기 하자.'), subject_switch_only=True),
                         'NEW_QUESTION')
        with self.assertRaisesRegex(ValueError, 'REPORTED_WORDS_SPEAKER_MISMATCH'):
            resolve_source_words(dict(message='아이가 [[said]]라고 말했어요.', evidence_turn_ids=['p'],
                                      reported_words=dict(quote=turn['text'], turn_id='p')),
                                 dict(session_evidence=[turn]))

    def test_starting_an_older_saved_plan_keeps_its_content_and_localizes_new_coaching_only(self):
        brief = {**MOON_ROUTE, 'saved_plan': {'id': 'saved-fixture', 'version': 2}}
        app = Rehearsal()
        with patch.object(app, 'prepare_starter', return_value=brief):
            row = app.begin(True, 'SYNTHETIC_TEXT', starter={'id': 'saved-fixture'}, language='ko',
                            coaching_enabled=False)
        try:
            self.assertEqual(app.engine.state.session_brief, brief)
            self.assertNotIn('language', app.engine.state.session_brief)
            self.assertEqual(app.engine.state.snapshot(0)['language'], 'ko')
            self.assertTrue(active_investigations(brief))
            self.assertEqual(active_investigations(brief, 'ko'), [])
        finally:
            app.control(row['session_id'], 'end')
