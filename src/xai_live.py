"""Service microphone adapter. Explicit readiness gates; no local/rules fallback."""
from copy import deepcopy
from decimal import Decimal
import json
import os
from queue import Queue, Empty
from threading import Event, Thread, Lock
from time import monotonic
from urllib.parse import urlencode
from uuid import uuid4

from .xai_speech import SETTINGS, LockedWords, validated_words, _zdr
from .live_transcription import LiveTranscription, MAX_STREAM_MS, SAMPLE_RATE
from .guided_events import SCHEMA_VERSION
from .speech_errors import SpeechUnavailable, SpeechProviderError

XAI_TRANSCRIPT_SOURCE = 'XAI_GROK_VOICE_TRANSCRIBE_2'


class DisabledSpeech:
    mode='STT_NOT_CONFIGURED'
    confidence_kind='NOT_PROVIDED_UNCALIBRATED'
    def readiness(self): return dict(enabled=False,code='CLOUD_AUDIO_PAUSED',message='Cloud audio remains paused until retention and audio-readiness checks are complete. You can start a text conversation.')
    def open_capture(self,*args,**kwargs): raise SpeechUnavailable(self.readiness()['message'])


class XAILiveSpeech:
    mode='XAI_STT_LIVE_SERVICE'
    confidence_kind='NOT_PROVIDED_UNCALIBRATED'
    def __init__(self,*,allow_paid_api=False,connector=None,key=None,retention_verified=None,audio_enabled=None,max_usd=.10,console_zdr_confirmed=False):
        self.allowed=allow_paid_api
        self._key=key or os.environ.get('XAI_API_KEY','')
        self.retention_verified=(os.environ.get('AGORA_XAI_RETENTION_VERIFIED')=='1') if retention_verified is None else retention_verified
        self.audio_enabled=(os.environ.get('AGORA_FAMILY_AUDIO_ENABLED')=='1') if audio_enabled is None else audio_enabled
        if not 0<max_usd<=.10: raise ValueError('Live development audio budget is capped at $0.10.')
        self.limit=Decimal(str(max_usd));self.reserved=Decimal(0);self.budget_lock=Lock();self.connector=connector
        self.retention_check=None
        self.console_zdr_confirmed=console_zdr_confirmed

    def retention_allowed(self, header):
        return header=='true' or (header=='UNKNOWN' and self.console_zdr_confirmed)
    def readiness(self):
        enabled=bool(self.allowed and self._key and self.retention_verified and self.audio_enabled)
        message='Cloud audio is configured; STT zero-retention is checked before audio is sent.'
        if not enabled:
            message='Cloud audio remains paused. Paid-call permission, xAI credentials, retention verification and explicit audio enablement are required.'
        if self.retention_check and not self.retention_verified:
            message='xAI has not confirmed zero data retention. Check Zero Data Retention in xAI Team Settings, then try again.'
        elif enabled and self.console_zdr_confirmed and self.retention_check and self.retention_check.get('zero_data_retention')=='MISSING_OR_UNRECOGNIZED':
            message='Using your confirmed xAI Console Active setting for this adult rehearsal; the API retention header is missing.'
        return dict(enabled=enabled,provider=self.mode,accuracy='NOT_ESTABLISHED',native_confidence='NOT_PROVIDED',
            retention_check=self.retention_check,
            retention_evidence='USER_CONFIRMED_CONSOLE_ACTIVE' if self.console_zdr_confirmed else 'PROVIDER_HEADER',message=message)

    def verify_retention(self):
        self.retention_check=self.probe_retention()
        self.retention_verified=(self.retention_check['status']=='RETENTION_CONFIRMED' or
            (self.console_zdr_confirmed and self.retention_check.get('zero_data_retention')=='MISSING_OR_UNRECOGNIZED'))
        return self.readiness()
    def _connect(self):
        connector=self.connector
        if connector is None:
            try: from websockets.sync.client import connect
            except ImportError: raise SpeechUnavailable('Install requirements-voice.txt.',code='VOICE_DEPENDENCY_MISSING') from None
            connector=connect
        settings=dict(SETTINGS,filler_words='false',sample_rate='16000',encoding='pcm',interim_results='true',endpointing='400',smart_turn='0.5',smart_turn_timeout='1000')
        return connector('wss://api.x.ai/v1/stt?'+urlencode(settings),additional_headers={'Authorization':'Bearer '+self._key},
            open_timeout=12,close_timeout=2,max_size=1_000_000)

    def probe_retention(self):
        """Inspect one STT upgrade response and close without sending application data."""
        if not self.allowed or not self._key:
            return dict(status='PAID_API_PERMISSION_REQUIRED' if not self.allowed else 'XAI_API_KEY_MISSING')
        try:
            socket=self._connect()
        except SpeechUnavailable as error:
            return dict(status=error.code)
        except Exception as error:
            http_status=getattr(getattr(error,'response',None),'status_code',None)
            return dict(status='XAI_LIVE_CONNECTION_ERROR',http_status=http_status if isinstance(http_status,int) else None)
        try:
            header=_zdr(getattr(getattr(socket,'response',None),'headers',None))
            return dict(status='RETENTION_CONFIRMED' if header=='true' else 'XAI_STT_RETENTION_UNVERIFIED',
                zero_data_retention={'true':'TRUE','false':'FALSE','UNKNOWN':'MISSING_OR_UNRECOGNIZED'}[header])
        finally:
            socket.close()

    def open_capture(self,session_id,stream_id,speaker,start_ms,speakers,*,duration_limit=MAX_STREAM_MS/1000):
        if not self.readiness()['enabled']: raise SpeechUnavailable(self.readiness()['message'],code='XAI_AUDIO_READINESS_REQUIRED')
        with self.budget_lock:
            reservation=Decimal(str((duration_limit+45)*.20/3600))
            if self.reserved+reservation>self.limit: raise SpeechUnavailable('Development audio budget reached.',code='XAI_AUDIO_BUDGET_EXHAUSTED')
            self.reserved+=reservation
        socket=None
        try:
            socket=self._connect()
            if not self.retention_allowed(_zdr(getattr(getattr(socket,'response',None),'headers',None))):
                socket.close();raise SpeechUnavailable('STT zero-data-retention was not confirmed. No microphone audio was sent.',code='XAI_STT_RETENTION_UNVERIFIED')
            ready=json.loads(socket.recv(timeout=12))
            if ready.get('type')!='transcript.created':
                socket.close();raise SpeechUnavailable('The speech stream did not become ready.')
            connected_at=monotonic()
            def settle(frames):
                seconds=max(frames/SAMPLE_RATE,monotonic()-connected_at)+45
                spent=min(reservation,Decimal(str(seconds))*Decimal('.20')/Decimal(3600))
                with self.budget_lock:self.reserved-=reservation-spent
            return XAILiveCapture(socket,session_id,stream_id,speaker,start_ms,speakers,duration_limit=duration_limit,on_release=settle)
        except SpeechUnavailable: raise
        except Exception:
            if socket:
                try:socket.close()
                except Exception:pass
            raise SpeechUnavailable('Could not open the xAI speech connection.',code='XAI_LIVE_CONNECTION_ERROR') from None

    def voice_note(self,audio,*,seconds=60):
        from .live_transcription import transcribe_voice_note
        return transcribe_voice_note(self,audio,seconds=seconds)


def main():
    import argparse

    parser=argparse.ArgumentParser(description='Check xAI STT retention without sending audio.')
    parser.add_argument('--probe-retention',action='store_true',required=True)
    parser.add_argument('--allow-paid-api',action='store_true',required=True)
    args=parser.parse_args()
    result=XAILiveSpeech(allow_paid_api=args.allow_paid_api).probe_retention()
    print(json.dumps(result))
    return 0 if result['status']=='RETENTION_CONFIRMED' else 1


class XAILiveCapture(LiveTranscription):
    def __init__(self,socket,session_id,stream_id,speaker,start_ms,speakers,*,duration_limit=MAX_STREAM_MS/1000,on_release=None):
        super().__init__(None,session_id,stream_id,speaker,start_ms,speakers)
        self.socket=socket;self.messages=Queue(maxsize=500);self.done=Event();self.closed=Event();self.error=None
        self.segments={};self.pending_words=LockedWords();self.audio_done=False;self.duration_limit=duration_limit
        self.on_release=on_release
        def receive():
            try:
                while not self.closed.is_set():
                    try: raw=socket.recv(timeout=.25)
                    except TimeoutError: continue
                    event=json.loads(raw)
                    if event.get('type')=='error': raise ValueError('provider error')
                    self.messages.put_nowait(event)
                    if event.get('type')=='transcript.done': self.done.set();break
            except Exception:
                if not self.closed.is_set(): self.error='XAI_STREAM_CONNECTION_OR_PROTOCOL_ERROR'
                self.done.set()
        self.receiver=Thread(target=receive,daemon=True,name='xai-stt-receive');self.receiver.start()

    def accept(self,audio):
        if self.closed.is_set() or self.audio_done: raise SpeechUnavailable('The speech capture is closed.')
        self.frames+=len(audio)//2;self.last_activity=monotonic()
        if self.frames>round(SAMPLE_RATE*self.duration_limit): raise SpeechUnavailable('Capture limit reached.')
        # Send only the caller-owned bounded chunk, never a session recording.
        try: self.socket.send(bytes(audio))
        except Exception: raise SpeechUnavailable('Speech audio could not be sent.',code='XAI_AUDIO_SEND_FAILED') from None
        return self.poll_events()

    def poll_events(self):
        try:return self._drain_events()
        except SpeechProviderError as error:raise SpeechUnavailable('Invalid speech finalization.',code=str(error)) from None

    def _drain_events(self):
        if self.error: raise SpeechUnavailable('The speech stream failed.',code=self.error)
        result=[]
        while True:
            try: message=self.messages.get_nowait()
            except Empty: break
            kind=message.get('type')
            if kind=='transcript.done' and not self.audio_done: raise SpeechUnavailable('Unexpected speech completion.')
            final=(kind=='transcript.partial' and message.get('is_final') is True and message.get('speech_final') is True)
            if kind=='transcript.partial':
                if message.get('is_final') is True:
                    words=validated_words(message.get('words',[]),self.frames/SAMPLE_RATE)
                    if not final:self.pending_words.update(words)
                if not final:
                    text=message.get('text')
                    if isinstance(text,str) and (preview:=self.to_event(dict(partial=text[:4000],source=XAI_TRANSCRIPT_SOURCE),False)):
                        result.append(preview)
                    continue
            elif kind=='transcript.done':
                words=validated_words(message.get('words',[]),self.frames/SAMPLE_RATE)
                self.pending_words.update(words)
                already={(w['start_ms'],w['end_ms'],w['text'],t['speaker_id'])
                         for t in self.segments.values() for w in t['word_timings']}
                words=[w for w in self.pending_words.words if (self.start_ms+round(w['start']*1000),
                    self.start_ms+round(w['end']*1000),w['text'],self.stream_id+':speaker:'+str(w['speaker'])) not in already]
                final=bool(words)
                if not words and message.get('text','').strip() and not already:
                    raise SpeechUnavailable('Final text has no verifiable word coverage.',code='XAI_FINAL_WORDS_MISSING')
            else: continue
            if not final: continue
            self.pending_words=LockedWords()
            groups=[]
            for word in words:
                if word.get('speaker') is None: raise SpeechUnavailable('Speaker labels are missing.',code='XAI_DIARIZATION_MISSING')
                if not groups or word['speaker']!=groups[-1][-1]['speaker'] or word['end']-groups[-1][0]['start']>20: groups.append([])
                groups[-1].append(word)
            for group in groups:
                sid=self.stream_id+':speaker:'+str(group[0]['speaker'])
                self.speakers.profiles.setdefault(sid,dict(vector=None,role='OTHER',frames=0))
                role=self.speakers.profiles[sid]['role'] if self.speaker=='AUTO' else self.speaker
                if role=='UNKNOWN': role='OTHER'
                start=self.start_ms+round(min(w['start'] for w in group)*1000)
                end=self.start_ms+round(max(w['end'] for w in group)*1000)
                tid=self.stream_id+':'+str(start)+':'+str(group[0]['speaker'])
                native=message.get('text') if kind=='transcript.partial' and len(groups)==1 else None
                text_value=native if isinstance(native,str) and native.strip() else ' '.join(w['text'] for w in group)
                old=self.segments.get(tid)
                if old and old['text']==text_value: continue
                turn_id=old['turn_id'] if old else self.turn_id if self.revision else tid
                revision=(old['transcript_version'] if old else self.revision)+1
                event=dict(schema_version=SCHEMA_VERSION,session_id=self.session_id,event_id=uuid4().hex,
                    event_type='TRANSCRIPT_CORRECTED' if old else 'TRANSCRIPT_FINAL',turn_id=turn_id,transcript_version=revision,
                    speaker=role,speaker_id=sid,role_source='PROVIDER',text=text_value,start_ms=start,end_ms=end,
                    source=XAI_TRANSCRIPT_SOURCE,input_kind='ADULT_AUDIO',timing_source='STREAM_SAMPLE_CLOCK',
                    asr_confidence=None,speaker_confidence=None,overlap_ms=None,
                    word_timings=[dict(text=w['text'],start_ms=self.start_ms+round(w['start']*1000),
                        end_ms=self.start_ms+round(w['end']*1000),confidence=None) for w in group])
                self.segments[tid]=event;result.append(deepcopy(event))
                if not old:
                    self.next_turn(min(end,self.start_ms+self.frames*1000//SAMPLE_RATE))
        return result

    def finish(self):
        if not self.audio_done:
            self.audio_done=True
            try:self.socket.send(json.dumps(dict(type='audio.done')))
            except Exception:raise SpeechUnavailable('Could not finish the speech stream.',code='XAI_AUDIO_DONE_FAILED') from None
        if not self.done.wait(12): raise SpeechUnavailable('Speech finalization timed out.',code='XAI_FINAL_DRAIN_TIMEOUT')
        events=self.poll_events()
        if preview:=self.retract():events.append(preview)
        return events

    def retract(self):
        event=super().retract()
        if event:event['source']=XAI_TRANSCRIPT_SOURCE
        return event
    def release(self):
        self.closed.set()
        try: self.socket.close()
        except Exception: pass
        self.receiver.join(timeout=1)
        while True:
            try: self.messages.get_nowait()
            except Empty: break
        self.segments.clear();self.pending_words=LockedWords();self.last_response=None;self.last_digest=None
        if self.on_release:
            settle,self.on_release=self.on_release,None
            settle(self.frames)

    def status(self):
        return dict(super().status(),provider='XAI_STT_LIVE_SERVICE',asr_confidence=None,
                    attribution='SESSION_LOCAL_PROVIDER_IDS',quality='UNMEASURED',audio_retention='BOUNDED_REQUEST_BUFFERS_ONLY')


if __name__=='__main__':
    raise SystemExit(main())
