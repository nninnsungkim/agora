"""Injected protocol/state tests. No real voice or model-quality claims."""
from contextlib import closing
import json
from queue import Queue,Empty
import unittest
from unittest.mock import patch

from src.soniox_live import SonioxLiveSpeech,SETTINGS
from src.speakers import SessionSpeakers
from src.speech_errors import SpeechUnavailable
from src.ede.state import ConversationState
from src.ede.engine import Engine
from src.ede.guided_reasoner import DisabledReasoner
from src.guided_events import validate_event


def token(text,speaker='1',start=0,end=100,final=False):
    return dict(text=text,speaker=speaker,start_ms=start,end_ms=end,is_final=final,confidence=.97)


class Socket:
    def __init__(self,tail=None):self.messages=Queue();self.sent=[];self.closed=False;self.tail=tail or []
    def send(self,value):
        self.sent.append(value)
        if value=='':self.messages.put(json.dumps(dict(tokens=self.tail,finished=True)))
    def recv(self,timeout=None):
        try:return self.messages.get(timeout=timeout)
        except Empty:raise TimeoutError from None
    def close(self):self.closed=True


class PausableSocket(Socket):
    def send(self, value):
        super().send(value)
        if value == json.dumps({'type':'finalize'}):
            self.messages.put(json.dumps(dict(tokens=[dict(text='<fin>',is_final=True)])))


class SonioxTests(unittest.TestCase):
    def service(self,socket):
        service=SonioxLiveSpeech(allow_paid_api=True,key='test-not-a-secret',audio_enabled=True,connector=lambda *a,**k:socket)
        service.verified=True
        return service

    def capture(self,socket=None):
        socket=socket or Socket();capture=self.service(socket).open_capture('s','stream','AUTO',20,SessionSpeakers())
        capture.accept(bytearray(64000));self.addCleanup(capture.release)
        return capture

    def apply(self,events,state):
        for event in events:
            event=validate_event(event,'s',state.turns.get(event['turn_id']))
            Engine(state,DisabledReasoner()).push(event)

    def test_auth_check_sends_no_audio_and_uses_documented_settings(self):
        socket=Socket();service=self.service(socket);service.verified=False
        result=service.verify_retention()
        self.assertTrue(result['enabled']);self.assertEqual(socket.sent,[json.dumps(SETTINGS),''])
        self.assertEqual(result['connection_check']['audio_bytes_sent'],0)
        self.assertEqual(result['retention_evidence'],'PUBLISHED_REALTIME_NO_STORAGE_POLICY')

    def test_endpoint_comparison_changes_only_the_requested_setting(self):
        socket=Socket()
        service=SonioxLiveSpeech(allow_paid_api=True,key='fixture-not-a-secret',audio_enabled=True,
            connector=lambda *args,**kwargs:socket,endpoint_latency_adjustment_level=1)
        service.verified=True
        capture=service.open_capture('s','stream','AUTO',20,SessionSpeakers())
        self.addCleanup(capture.release)
        expected=dict(SETTINGS,endpoint_latency_adjustment_level=1)
        self.assertEqual(json.loads(socket.sent[0]),expected)
        self.assertEqual(capture.status()['settings'],expected)
        self.assertEqual(service.readiness()['settings'],expected)
        self.assertEqual(SETTINGS['endpoint_latency_adjustment_level'],0)

    def test_missing_key_or_permission_blocks_before_socket(self):
        called=[]
        service=SonioxLiveSpeech(key='test',connector=lambda *a,**k:called.append(1),audio_enabled=True)
        self.assertFalse(service.verify_retention()['enabled'])
        with self.assertRaises(SpeechUnavailable):service.open_capture('s','a','AUTO',0,SessionSpeakers())
        self.assertEqual(called,[])

    def test_only_exact_empty_audio_response_passes_zero_audio_probe(self):
        for error,allowed in [(dict(error_code=400,error_type='invalid_request',error_message='No audio received.'),True),
                (dict(error_code=401,error_type='unauthorized',error_message='No audio received.'),False),
                (dict(error_code=400,error_type='invalid_request',error_message='Invalid model'),False)]:
            socket=Socket();socket.messages.put(json.dumps(error));service=self.service(socket)
            self.assertEqual(service.verify_retention()['enabled'],allowed)

    def test_provisional_voice_can_change_and_shrink_without_duplicating_words(self):
        capture=self.capture();state=ConversationState('s');state.controls['consent_active']=True
        capture.messages.put(dict(tokens=[token('Six','1'),token(' no','2',100,200)]))
        first=capture.poll_events();self.apply(first,state)
        capture.messages.put(dict(tokens=[token('Six, no, sixteen','2',0,300)]))
        second=capture.poll_events();self.apply(second,state)
        self.assertEqual(second[-1]['event_type'],'TRANSCRIPT_RETRACTED')
        self.assertNotEqual(first[0]['speaker_id'],second[0]['speaker_id'])
        capture.messages.put(dict(tokens=[token('Six, no, sixteen','2',0,300,True),dict(text='<end>',is_final=True)]))
        self.apply(capture.poll_events(),state)
        live=[t for t in state.turns.values() if t['transcript_status']!='RETRACTED']
        self.assertEqual(len(live),1);self.assertEqual(live[0]['text'],'Six, no, sixteen')
        self.assertEqual(live[0]['transcript_status'],'FINAL');self.assertIsNone(live[0]['asr_confidence'])

    def test_final_prefix_appends_once_and_subwords_keep_timing(self):
        capture=self.capture()
        capture.messages.put(dict(tokens=[token('It can','1',0,100,True),token("'t",'1',100,150)]))
        capture.poll_events()
        capture.messages.put(dict(tokens=[token("'t",'1',100,150,True),token(' fall.','1',150,300,True),dict(text='<end>',is_final=True)]))
        final=[e for e in capture.poll_events() if e['event_type']=='TRANSCRIPT_FINAL']
        self.assertEqual(final[0]['text'],"It can't fall.")
        self.assertEqual([w['text'] for w in final[0]['word_timings']],['It',"can't",'fall'])
        self.assertEqual(final[0]['word_timings'][1]['end_ms'],170)
        self.assertEqual(final[0]['word_timings'][1]['confidence'],.97)
        self.assertEqual(capture.poll_events(),[])

    def test_preparation_hint_uses_only_confirmed_tokens_in_the_open_child_turn(self):
        capture = self.service(Socket()).open_capture('s', 'stream', 'CHILD', 20, SessionSpeakers())
        self.addCleanup(capture.release)
        capture.accept(bytearray(64000))
        head = token('Could we put wheels on it', '1', 0, 600)
        tail = token(' so we can', '1', 600, 900)
        capture.messages.put(dict(tokens=[head, tail]))
        (preview,) = capture.poll_events()
        self.assertIsNone(capture.preparation_hint())

        capture.messages.put(dict(tokens=[dict(head, is_final=True), tail]))
        self.assertEqual(capture.poll_events(), [])
        self.assertEqual(capture.preparation_hint(), (preview['turn_id'], head['text']))

        capture.messages.put(dict(tokens=[token(' actually no.', '1', 600, 1000, True),
                                         dict(text='<end>', is_final=True)]))
        (final,) = capture.poll_events()
        self.assertEqual(final['text'], head['text'] + ' actually no.')
        self.assertIsNone(capture.preparation_hint())

    def test_provisional_hint_requires_two_provider_frames_and_expires_at_endpoint(self):
        capture = self.service(Socket()).open_capture('s', 'stream', 'CHILD', 0, SessionSpeakers())
        self.addCleanup(capture.release)
        capture.accept(bytearray(64000))
        guess = token('We should let the last bus wait', '1', 0, 700)
        capture.messages.put(dict(tokens=[guess]))
        preview, = capture.poll_events()
        self.assertFalse(capture.stable_preview)
        capture.poll_events()
        self.assertFalse(capture.stable_preview)
        capture.messages.put(dict(tokens=[guess]))
        capture.poll_events()
        self.assertEqual(capture.stable_preview, (preview['turn_id'], guess['text']))
        self.assertIsNone(capture.preparation_hint())
        revised = token('No, the bus should go.', '1', 0, 1000, True)
        capture.messages.put(dict(tokens=[revised, dict(text='<end>', is_final=True)]))
        final, = capture.poll_events()
        self.assertEqual(final['text'], revised['text'])
        self.assertFalse(capture.stable_preview)

    def test_overlapping_speakers_keep_independent_times_and_ids(self):
        capture=self.capture()
        capture.messages.put(dict(tokens=[token('Maybe','1',100,500,True),token(' No','2',200,400,True),token(' Wait','3',350,550,True),dict(text='<end>',is_final=True)]))
        events=capture.poll_events()
        self.assertEqual(len({e['speaker_id'] for e in events}),3)
        self.assertEqual(events[1]['start_ms'],220)
        self.assertEqual(events[0]['end_ms'],520)
        self.assertTrue(all(e['speaker_confidence'] is None for e in events))
        self.assertEqual([e['text'] for e in events],['Maybe','No','Wait'])

    def test_missing_speaker_is_not_invented(self):
        capture=self.capture();capture.messages.put(dict(tokens=[token('Maybe',None,0,100,True),dict(text='<end>',is_final=True)]))
        event,=capture.poll_events();self.assertIsNone(event['speaker_id']);self.assertIsNone(event['asr_confidence'])

    def test_stop_drains_final_tail_and_releases_owned_state(self):
        socket=Socket([token('The end.','1',0,100,True)])
        capture=self.capture(socket);events=capture.finish()
        self.assertEqual(events[0]['text'],'The end.');self.assertTrue(capture.finished)
        capture.release();self.assertTrue(socket.closed);self.assertEqual(capture.pending,[]);self.assertEqual(capture.preview,[])

    def test_provisional_tail_cannot_be_promoted_at_finish(self):
        capture=self.capture(Socket([token('Wrong guess')]))
        with self.assertRaises(SpeechUnavailable):capture.finish()

    def test_malformed_times_and_confidence_are_visible_failures(self):
        for bad in [token('x',start=-1),dict(token('x'),confidence=float('nan')),token('x',end=90000)]:
            capture=self.capture();capture.messages.put(dict(tokens=[bad]))
            with self.assertRaises(SpeechUnavailable):capture.poll_events()

    def test_new_connection_does_not_reuse_prior_voice_identity(self):
        service=self.service(Socket());first=self.capture()
        second=service.open_capture('s','other-stream','AUTO',0,first.speakers);self.addCleanup(second.release)
        second.accept(bytearray(6400))
        for capture in [first,second]:capture.messages.put(dict(tokens=[token('Hi',final=True),dict(text='<end>',is_final=True)]))
        first_id=first.poll_events()[0]['speaker_id'];second_id=second.poll_events()[0]['speaker_id']
        self.assertNotEqual(first_id,second_id)
        self.assertNotEqual(first_id.split(':speaker:')[-1],second_id.split(':speaker:')[-1])

    def live_app(self):
        from src.iphone_experiment import Rehearsal
        sockets=[]
        def connect(*args,**kwargs):
            socket=PausableSocket()
            sockets.append(socket)
            return socket
        service=SonioxLiveSpeech(allow_paid_api=True,key='test',audio_enabled=True,connector=connect)
        service.verified=True
        app=Rehearsal(transcribe=service)
        sid=app.begin(True,coaching_enabled=False)['session_id']
        self.addCleanup(app.control,sid,'end')
        app.start_stream(sid,'first','AUTO',compact_response=True)
        return app,sid,sockets

    def utterance(self, app, sid, stream_id, sequence, label, start_ms=0, text='Maybe'):
        app.stream_chunk(sid,stream_id,sequence,bytes(6400))
        app.live.messages.put(dict(tokens=[token(text,label,start_ms,start_ms+150,True),
                                           dict(text='<end>',is_final=True)]))
        app.poll_stream()
        return app.engine.state.latest_turn()

    def test_pause_keeps_diarizer_roles_and_rebases_turn_and_word_clocks(self):
        app,sid,sockets=self.live_app()
        reserved=app.transcribe.reserved
        adult=self.utterance(app,sid,'first',0,'1')
        child=self.utterance(app,sid,'first',1,'2',200)
        app.speakers.assign(adult['speaker_id'],'PARENT')
        app.speakers.assign(child['speaker_id'],'CHILD')
        app.finish_stream(sid,'first',pause=True)
        app.control(sid,'pause')
        self.assertTrue(app.view(sid)['speaker_context_held'])
        self.assertIsNone(app.live)
        self.assertTrue(app.finish_stream(sid,'first',pause=True)['duplicate_finish'])
        with self.assertRaises(ValueError):app.stream_chunk(sid,'first',2,bytes(6400))
        with self.assertRaises(ValueError):app.start_stream(sid,'second','AUTO')
        app.suspended_capture.last_keepalive-=9
        app.expire_stream()
        self.assertEqual(sockets[0].sent[-2:],[json.dumps({'type':'finalize'}),json.dumps({'type':'keepalive'})])
        app.started-=12
        app.control(sid,'resume')
        origin=app.start_stream(sid,'second','AUTO',compact_response=True)['stream']['audio_origin_ms']
        first_back=self.utterance(app,sid,'second',0,'2',400,'I changed my mind.')
        self.assertEqual((first_back['speaker_id'],first_back['speaker']),(child['speaker_id'],'CHILD'))
        self.assertEqual(first_back['start_ms'],origin)
        self.assertEqual(first_back['word_timings'][0]['start_ms'],origin)
        next_back=self.utterance(app,sid,'second',1,'1',600)
        self.assertEqual(next_back['speaker_id'],adult['speaker_id'])
        self.assertEqual(len(sockets),1)
        self.assertEqual(app.transcribe.reserved,reserved)
        app.finish_stream(sid,'second')
        self.assertTrue(sockets[0].closed)
        self.assertTrue(all(p['vector'] is None for p in app.speakers.profiles.values()))

    def test_expired_pause_does_not_assign_old_parent_role_to_new_child_with_same_native_label(self):
        app,sid,sockets=self.live_app()
        old=self.utterance(app,sid,'first',0,'1',text='How did you decide?')
        app.speakers.assign(old['speaker_id'],'PARENT')
        app.finish_stream(sid,'first',pause=True)
        app.control(sid,'pause')
        hold=app.suspended_capture
        with patch('src.soniox_live.monotonic', return_value=hold.hold_until+.01):
            app.expire_stream()
        self.assertTrue(sockets[0].closed)
        self.assertFalse(app.view(sid)['speaker_context_held'])
        app.control(sid,'resume')
        app.start_stream(sid,'second','AUTO',compact_response=True)
        fresh=self.utterance(app,sid,'second',0,'1',text='I put mine here.')
        self.assertNotEqual(old['speaker_id'],fresh['speaker_id'])
        self.assertEqual(fresh['speaker'],'OTHER')
        self.assertEqual(len(sockets),2)

    def test_socket_lifetime_and_withdrawal_bound_an_unattended_pause(self):
        app,sid,sockets=self.live_app()
        self.utterance(app,sid,'first',0,'1')
        capture=app.live
        capture.socket_started-=capture.duration_limit-3
        app.finish_stream(sid,'first',pause=True)
        self.assertEqual(capture.hold_until,capture.socket_started+capture.duration_limit)
        app.control(sid,'pause')
        app.engine.controls(consent_active=False)
        app.expire_stream()
        self.assertTrue(sockets[0].closed)
        self.assertFalse(capture.identities)
        app.control(sid,'resume')
        with self.assertRaises(ValueError):app.start_stream(sid,'second','AUTO')

    def test_export_preserves_full_source_and_has_no_audio(self):
        from src.family.repository import Repository
        from src.family.service import FamilyService
        with closing(Repository('sqlite:///:memory:',initialize=True)) as repo:
            app=FamilyService(repo,'test',transcribe=self.service(Socket()),recording_test=True)
            try:
                session=app.rehearsal.begin_context(dict(input_kind='ADULT_AUDIO',adult_script_consent=True))
                exported=app.rehearsal.export_recording(session['session_id'])
                self.assertFalse(exported['raw_audio_included']);self.assertEqual(exported['quality'],'NOT_MEASURED')
                self.assertEqual(exported['turns'],[])
                app.rehearsal.audio_operations.append(dict(state='PROVIDER_FAILED',error_code='failure'))
                self.assertEqual(app.rehearsal.export_recording(session['session_id'])['status'],'INCOMPLETE')
            finally:app.close()

    def test_limit_flushes_last_words_and_waits_for_parent_end(self):
        from src.family.repository import Repository
        from src.family.service import FamilyService
        from src.live_transcription import SAMPLE_RATE
        for boundary in ('wall','samples'):
            with self.subTest(boundary=boundary), closing(Repository('sqlite:///:memory:',initialize=True)) as repo:
                socket=Socket([token('Last words.','1',0,100,True)])
                service=FamilyService(repo,'limit-test',transcribe=self.service(socket),family_voice=True)
                try:
                    service.onboard(dict(context_consent_active=True,parent_name='Avery',child_name='Robin'))
                    app=service.rehearsal
                    sid=app.begin_context(dict(input_kind='ADULT_AUDIO',adult_script_consent=True,
                                               child_assent=True,share_recording_transcript=False))['session_id']
                    app.start_stream(sid,'mic','AUTO',compact_response=True)
                    if boundary=='wall':
                        app.live.socket_started-=app.live.duration_limit
                    else:
                        app.live.frames=round(app.live.duration_limit*SAMPLE_RATE)-2
                    packet=bytes(6400)
                    response=app.stream_chunk(sid,'mic',0,packet)
                    self.assertTrue(response['capture_limit_reached'])
                    self.assertEqual(response['stream']['next_sequence'],1)
                    self.assertEqual(len([v for v in socket.sent if v=='']),1)
                    self.assertEqual(len(next(v for v in socket.sent if isinstance(v,bytes))),len(packet) if boundary=='wall' else 4)
                    self.assertTrue(socket.closed)
                    self.assertEqual(app.phase,'live')
                    self.assertTrue(app.stream_chunk(sid,'mic',0,packet)['duplicate_chunk'])
                    with self.assertRaises(ValueError):app.stream_chunk(sid,'mic',0,bytes(32))
                    self.assertTrue(app.finish_stream(sid,'mic')['duplicate_finish'])
                    app.control(sid,'end')
                    export=app.export_recording(sid)
                    self.assertEqual(export['status'],'COMPLETE')
                    self.assertEqual(export['operations'][0]['stop_reason'],'CAPTURE_LIMIT_REACHED')
                    self.assertEqual([t['text'] for t in export['turns']],['Last words.'])
                    self.assertFalse(export['raw_audio_included'])
                finally:service.close()

    def test_failed_provider_drain_at_limit_is_still_incomplete(self):
        app,sid,sockets=self.live_app()
        app.live.socket_started-=app.live.duration_limit
        def fail_close(data):
            if data=='':raise OSError('fixture close failed')
        sockets[0].send=fail_close
        with self.assertRaises(SpeechUnavailable):app.stream_chunk(sid,'first',0,bytes(6400))
        op=app.audio_operations[-1]
        self.assertEqual((op['state'],op['error_code']),('PROCESSING_FAILED','SONIOX_FINISH_FAILED'))
        self.assertEqual(app.phase,'live')


if __name__=='__main__':unittest.main()
