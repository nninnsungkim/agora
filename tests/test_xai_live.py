"""Injected xAI socket tests; no audio upload or model-accuracy claim."""
import json
from queue import Queue, Empty
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qs, urlparse
from src.xai_live import XAILiveSpeech
from src.speakers import SessionSpeakers
from src.speech_errors import SpeechUnavailable


class Socket:
    def __init__(self,zdr='true'):
        self.response=SimpleNamespace(headers={'x-zero-data-retention':zdr});self.queue=Queue();self.sent=[];self.closed=False
        self.queue.put(json.dumps(dict(type='transcript.created')))
    def recv(self,timeout=None):
        try:return self.queue.get(timeout=timeout)
        except Empty:raise TimeoutError from None
    def send(self,data):
        self.sent.append(data)
        if isinstance(data,str) and json.loads(data)['type']=='audio.done':
            self.queue.put(json.dumps(dict(type='transcript.partial',is_final=True,speech_final=True,text='A final idea.',
                words=[dict(text='A final idea.',start=0,end=.1,speaker=0)])))
            self.queue.put(json.dumps(dict(type='transcript.done',text='',words=[])))
    def close(self):self.closed=True


class XAILiveTests(unittest.TestCase):
    def service(self,socket,**kwargs):
        return XAILiveSpeech(allow_paid_api=True,key='fixture-not-a-key',connector=lambda *a,**k:socket,
            retention_verified=True,audio_enabled=True,**kwargs)
    def test_readiness_blocks_before_connection(self):
        called=[]
        service=XAILiveSpeech(allow_paid_api=True,key='fixture',connector=lambda *a,**k:called.append(1),retention_verified=False,audio_enabled=True)
        with self.assertRaises(SpeechUnavailable):service.open_capture('s','stream','AUTO',0,SessionSpeakers())
        self.assertEqual(called,[])
    def test_unconfirmed_retention_sends_no_audio(self):
        socket=Socket('UNKNOWN')
        with self.assertRaises(SpeechUnavailable) as error:self.service(socket).open_capture('s','stream','AUTO',0,SessionSpeakers())
        self.assertEqual(error.exception.code,'XAI_STT_RETENTION_UNVERIFIED');self.assertEqual(socket.sent,[])

    def test_confirmed_console_handles_missing_header_but_never_false(self):
        for header,allowed in (('UNKNOWN',True),('false',False)):
            socket=Socket(header)
            service=self.service(socket,console_zdr_confirmed=True)
            readiness=service.verify_retention()
            self.assertEqual(readiness['enabled'],allowed)
            self.assertEqual(readiness['retention_evidence'],'USER_CONFIRMED_CONSOLE_ACTIVE')
            self.assertEqual(socket.sent,[])
        socket=Socket('false')
        with self.assertRaises(SpeechUnavailable):
            self.service(socket,console_zdr_confirmed=True).open_capture('s','one','AUTO',0,SessionSpeakers())
        self.assertEqual(socket.sent,[])

    def test_live_stream_requests_filler_removal(self):
        requests=[]
        service=XAILiveSpeech(allow_paid_api=True,key='fixture',connector=lambda url,**kwargs:requests.append(url) or Socket())
        service.probe_retention()
        query=parse_qs(urlparse(requests[0]).query)
        self.assertEqual(query['filler_words'],['false'])
        self.assertEqual(query['language'],['en'])
        self.assertEqual(query['diarize'],['true'])
    def test_retention_probe_reads_one_handshake_without_enabling_or_sending_audio(self):
        for headers, status, flag in (
                ({},'XAI_STT_RETENTION_UNVERIFIED','MISSING_OR_UNRECOGNIZED'),
                ({'x-zero-data-retention':'false'},'XAI_STT_RETENTION_UNVERIFIED','FALSE'),
                ({'x-zero-data-retention':'true'},'RETENTION_CONFIRMED','TRUE')):
            with self.subTest(flag=flag):
                socket=Socket();socket.response.headers=headers
                calls=[]
                def connect(url, **options):
                    calls.append(url)
                    return socket
                service=XAILiveSpeech(allow_paid_api=True,key='fixture',connector=connect,retention_verified=False,audio_enabled=False)
                self.assertEqual(service.probe_retention(),dict(status=status,zero_data_retention=flag))
                self.assertEqual(len(calls),1)
                self.assertTrue(calls[0].startswith('wss://api.x.ai/v1/stt?'))
                self.assertTrue(socket.closed)
                self.assertEqual(socket.sent,[])
                self.assertEqual(socket.queue.qsize(),1)
                self.assertFalse(service.readiness()['enabled'])
    def test_final_drain_preserves_tail_and_missing_confidence(self):
        socket=Socket();speakers=SessionSpeakers();capture=self.service(socket).open_capture('s','stream','AUTO',10,speakers)
        try:
            capture.accept(bytearray(6400));events=capture.finish()
            self.assertEqual(len(events),1);self.assertEqual(events[0]['text'],'A final idea.')
            self.assertIsNone(events[0]['asr_confidence']);self.assertEqual(events[0]['speaker'],'OTHER')
            self.assertTrue(speakers.profiles);self.assertEqual(capture.poll_events(),[])
            self.assertEqual(events[0]['start_ms'],10)
        finally:capture.release()
        self.assertTrue(socket.closed);self.assertEqual(capture.segments,{})
    def test_provisional_transcript_is_never_promoted(self):
        socket=Socket();capture=self.service(socket).open_capture('s','stream','AUTO',0,SessionSpeakers())
        try:
            socket.queue.put(json.dumps(dict(type='transcript.partial',is_final=False,speech_final=False,text='A wrong guess.',words=[])))
            capture.accept(bytearray(6400));events=capture.finish()
            self.assertNotIn('wrong',json.dumps([event for event in events if event['event_type']=='TRANSCRIPT_FINAL']))
        finally:capture.release()

    def test_retract_only_the_current_interim_turn(self):
        socket=Socket();capture=self.service(socket).open_capture('s','stream','AUTO',0,SessionSpeakers())
        try:
            capture.messages.put_nowait(dict(type='transcript.partial',is_final=False,speech_final=False,text='It sagged'))
            preview,=capture.poll_events()
            retracted=capture.retract()
            self.assertEqual(preview['turn_id'],retracted['turn_id'])
            self.assertEqual(retracted['event_type'],'TRANSCRIPT_RETRACTED')
            self.assertEqual(retracted['source'],preview['source'])
            self.assertIsNone(capture.retract())
        finally:capture.release()
    def test_development_budget_is_bounded_across_captures(self):
        socket=Socket();service=self.service(socket);capture=service.open_capture('s','one','AUTO',0,SessionSpeakers())
        capture.frames=16000*900
        capture.release()
        with self.assertRaises(SpeechUnavailable) as error:service.open_capture('s','two','AUTO',0,SessionSpeakers())
        self.assertEqual(error.exception.code,'XAI_AUDIO_BUDGET_EXHAUSTED')

    def test_pausing_short_capture_releases_unused_budget_once(self):
        socket=Socket();service=self.service(socket);capture=service.open_capture('s','one','AUTO',0,SessionSpeakers())
        reserved=service.reserved
        capture.release()
        spent=service.reserved
        self.assertGreater(spent,0);self.assertLess(spent,reserved)
        capture.release()
        self.assertEqual(service.reserved,spent)
        service.connector=lambda *args,**kwargs:Socket()
        resumed=service.open_capture('s','two','AUTO',0,SessionSpeakers())
        resumed.release()
