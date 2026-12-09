"""Injected transport/contract checks, not actual xAI accuracy measurements."""
import asyncio
from email.parser import BytesParser
from io import BytesIO
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from urllib.error import HTTPError
import wave

from src.speech_errors import SpeechProviderError
from src.xai_speech import (XAIFileSpeech,XAIStreamingSpeech,SpeechBudget,LockedWords,
    PUBLIC_AUDIO,final_turn_events,validated_words,replay_stream_events)
from src.iphone_experiment import Rehearsal


def wav():
    output=BytesIO()
    with wave.open(output,'wb') as w:
        w.setparams((1,2,16000,0,'NONE','not compressed'));w.writeframes(b'\x01\x00'*3200)
    return output.getvalue()


def words(speaker=0):
    return [dict(text='I',start=0.,end=.04,speaker=speaker),
            dict(text="can't",start=.04,end=.08,speaker=speaker),
            dict(text='agree',start=.08,end=.15,speaker=speaker)]


class Response(BytesIO):
    headers={'x-zero-data-retention':'false'}


class Socket:
    def __init__(self,events):
        self.events=iter(events);self.ready=False;self.sent=[];self.done=asyncio.Event();self.closed=False
        self.response=NS(headers={'x-zero-data-retention':'true'})
    async def __aenter__(self): return self
    async def __aexit__(self,*args): self.closed=True
    async def send(self,data):
        self.sent.append(data)
        if isinstance(data,str) and json.loads(data)['type']=='audio.done': self.done.set()
    async def recv(self):
        if not self.ready: self.ready=True;return '{"type":"transcript.created"}'
        await self.done.wait()
        try: return json.dumps(next(self.events))
        except StopIteration: raise ConnectionResetError('fixture secret must not be logged')


async def immediate_sleep(seconds): await asyncio.sleep(0)


class XAISpeechTests(unittest.TestCase):
    def test_overlapping_word_times_cannot_reorder_native_final_text(self):
        overlapping=[dict(text='one',start=.1,end=.18,speaker=0),dict(text='two',start=0.,end=.15,speaker=1)]
        events=[{'event':dict(type='transcript.partial',text='one two',words=overlapping,
                    is_final=True,speech_final=True,start=0.)},
                {'event':dict(type='transcript.done',text='',words=[],duration=.2)}]
        result=replay_stream_events(events,.2)
        self.assertEqual(result['text'],'one two')
        self.assertEqual([w['text'] for w in result['words']],['one','two'])
        self.assertEqual(result['text_source'],'NATIVE_UTTERANCE_FINALS')
    def test_empty_completion_flush_preserves_locked_text_without_promoting_interims(self):
        events=[{'event':dict(type='transcript.partial',text='wrong interim',words=words(1),is_final=False,speech_final=False)},
                {'event':dict(type='transcript.partial',text="I can't agree",words=words(),is_final=True,speech_final=True)},
                {'event':dict(type='transcript.done',text='',words=[],duration=.2)}]
        result=replay_stream_events(events,.2)
        self.assertEqual(result['text'],"I can't agree")
        self.assertEqual(result['provider_response']['text'],'')
        self.assertEqual(len(result['words']),3)
        self.assertEqual(replay_stream_events([events[0],events[-1]],.2)['text'],'')

    def test_timed_completion_tail_is_merged_once(self):
        events=[{'event':dict(type='transcript.partial',text="I can't",words=words()[:2],is_final=True)},
                {'event':dict(type='transcript.done',text='agree',words=words()[2:],duration=.2)}]
        result=replay_stream_events(events,.2)
        self.assertEqual(result['text'],"I can't agree")
        self.assertEqual(len(result['words']),3)

    def file(self,**kwargs):
        return XAIFileSpeech(allow_paid_api=True,allow_public_audio_upload=True,key='fixture-secret',**kwargs)
    def stream(self,socket,**kwargs):
        return XAIStreamingSpeech(allow_paid_api=True,allow_public_audio_upload=True,key='fixture-secret',
            connector=lambda *a,**k:socket,sleeper=immediate_sleep,**kwargs)

    def test_opt_ins_scope_and_budget_are_checked_before_upload(self):
        for paid,public in ((False,False),(True,False),(False,True)):
            with self.assertRaises(ValueError): XAIFileSpeech(allow_paid_api=paid,allow_public_audio_upload=public,key='fixture')
        p=self.file()
        with patch('src.xai_speech.urlopen') as call:
            with self.assertRaises(ValueError): p.transcribe(wav(),input_kind='FAMILY_AUDIO')
            with self.assertRaises(ValueError): p.transcribe(wav()[:-4],input_kind=PUBLIC_AUDIO)
            call.assert_not_called()
        self.assertEqual(p.budget.reservations,[])
        budget=SpeechBudget(max_usd=.00001)
        with self.assertRaises(SpeechProviderError): budget.reserve('STREAM',1)

    def test_file_parameters_precede_file_and_owned_request_body_is_cleared(self):
        original=wav();seen={}
        def response(request,**kwargs):
            seen['request']=request
            mime=b'Content-Type: '+request.get_header('Content-type').encode()+b'\r\n\r\n'+bytes(request.data)
            parts=BytesParser().parsebytes(mime).get_payload()
            names=[p.get_param('name',header='content-disposition') for p in parts]
            seen['names']=names;seen['parts']={name:p.get_payload(decode=True) for name,p in zip(names,parts)}
            return Response(json.dumps(dict(text="I can't agree",words=words(),end_of_turn_confidence=1)).encode())
        provider=self.file()
        with patch('src.xai_speech.urlopen',side_effect=response): result=provider.transcribe(original,input_kind=PUBLIC_AUDIO)
        self.assertEqual(seen['names'][-1],'file')
        self.assertEqual(seen['parts']['file'],original)
        self.assertEqual(seen['parts']['filler_words'],b'true')
        self.assertEqual(seen['parts']['format'],b'false')
        self.assertNotIn('keyterm',seen['parts']);self.assertNotIn('prompt',seen['parts'])
        self.assertIsNone(seen['request'].data)
        self.assertIsNone(result['asr_confidence'])
        self.assertEqual(provider.telemetry[-1]['zdr_header'],'false')
        self.assertNotIn('fixture-secret',json.dumps(provider.telemetry))

    def test_provider_failure_is_not_retried_or_logged_with_sensitive_body(self):
        provider=self.file()
        failure=HTTPError('https://api.x.ai/v1/stt',401,'No',{},BytesIO(b'fixture-secret'))
        with patch('src.xai_speech.urlopen',side_effect=failure) as request:
            with self.assertRaisesRegex(SpeechProviderError,'XAI_HTTP_401'): provider.transcribe(wav(),input_kind=PUBLIC_AUDIO)
            self.assertEqual(request.call_count,1)
        self.assertNotIn('fixture-secret',json.dumps(provider.telemetry))

    def test_locked_word_updates_deduplicate_cumulative_finals_and_correct_speaker(self):
        ledger=LockedWords();ledger.update(words()[:2]);ledger.update(words());ledger.update(words())
        self.assertEqual(len(ledger.words),3);self.assertEqual(ledger.revisions,2)
        ledger.update(words(1))
        self.assertEqual([w['speaker'] for w in ledger.words],[1,1,1])

    def test_stream_final_is_authoritative_and_turn_confidence_is_not_asr_confidence(self):
        chunks=[dict(type='transcript.partial',text='I can',words=[],is_final=False,speech_final=False),
            dict(type='transcript.partial',text="I can't",words=words()[:2],is_final=True,speech_final=False),
            dict(type='transcript.partial',text="I can't agree",words=words(),is_final=True,speech_final=True,end_of_turn_confidence=1),
            dict(type='transcript.done',text="I can't agree",duration=.2)]
        socket=Socket(chunks);provider=self.stream(socket)
        result=provider.transcribe(wav(),input_kind=PUBLIC_AUDIO)
        self.assertEqual(result['text'],"I can't agree");self.assertEqual(len(result['words']),3)
        self.assertIsNone(result['asr_confidence']);self.assertTrue(socket.closed)
        self.assertEqual(provider.telemetry[-1]['partial_events'],1)
        self.assertEqual(provider.telemetry[-1]['chunk_final_events'],1)
        self.assertEqual(provider.telemetry[-1]['utterance_final_events'],1)
        self.assertEqual(provider.telemetry[-1]['zdr_header'],'true')
        self.assertEqual(sum(len(p) for p in socket.sent if isinstance(p,bytes)),6400)

    def test_stream_error_and_missing_done_are_visible(self):
        for events in ([dict(type='error',message='fixture-secret')],[]):
            socket=Socket(events);provider=self.stream(socket)
            with self.assertRaises(SpeechProviderError): provider.transcribe(wav(),input_kind=PUBLIC_AUDIO)
            self.assertTrue(socket.closed)
            self.assertNotIn('fixture-secret',json.dumps(provider.telemetry))

    def test_malformed_words_and_final_flags_cannot_be_accepted(self):
        for field,value in [('end',float('nan')),('speaker',-1),('start',-.1)]:
            candidate=words();candidate[0][field]=value
            with self.assertRaises(SpeechProviderError): validated_words(candidate,.2)
        socket=Socket([dict(type='transcript.partial',text='invalid',words=[],is_final=False,speech_final=True)])
        with self.assertRaisesRegex(SpeechProviderError,'XAI_INVALID_FINAL_FLAGS'):
            self.stream(socket).transcribe(wav(),input_kind=PUBLIC_AUDIO)

    def test_final_word_speaker_spans_reach_state_without_bypassing_asr_guard(self):
        app=Rehearsal();sid=app.begin(True)['session_id']
        source=words();source[-1]['speaker']=1
        events=final_turn_events(dict(text="I can't agree",words=source),sid)
        self.assertEqual(len(events),2)
        for event in events:
            app.now=lambda:1000
            result=app.ingest(sid,event)
            self.assertNotEqual(result['decision'],'SHOW')
        self.assertEqual(app.engine.state.controls['asr_reliability'],'INSUFFICIENT')
        self.assertTrue(all(t['speaker']=='OTHER' for t in app.engine.state.turns.values()))
        self.assertTrue(all(t['asr_confidence'] is None for t in app.engine.state.turns.values()))

    def test_disagreement_between_final_text_and_word_evidence_is_observable(self):
        with self.assertRaisesRegex(SpeechProviderError,'XAI_TEXT_WORD_MISMATCH'):
            final_turn_events(dict(text='I can agree',words=words()),'s')
