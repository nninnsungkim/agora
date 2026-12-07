"""Continuous Soniox recording trial. Provider tokens remain the evidence.

No audio files, voiceprints, second recognizer, or model-confidence calibration.
"""
from copy import deepcopy
from decimal import Decimal
import json
import math
import os
from queue import Queue, Empty
import re
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from .guided_events import SCHEMA_VERSION
from .ede.session_language import session_language
from .live_transcription import LiveTranscription, MAX_STREAM_MS, SAMPLE_RATE
from .speech_errors import SpeechUnavailable

SETTINGS = dict(model='stt-rt-v6', audio_format='pcm_s16le', sample_rate=16000,
    num_channels=1, language_hints=['en'], language_hints_strict=True,
    enable_speaker_diarization=True, enable_endpoint_detection=True,
    endpoint_latency_adjustment_level=0, endpoint_sensitivity=0., max_endpoint_delay_ms=2000)
POLICY = 'https://docs.soniox.com/security-and-privacy'
SOURCE = 'SONIOX_STT_RT_V6'
PAUSE_GRACE_SECONDS = 120
KEEPALIVE_INTERVAL_SECONDS = 8


class SonioxLiveSpeech:
    mode = 'SONIOX_STT_LIVE_SERVICE'
    confidence_kind = 'NATIVE_TOKEN_CONFIDENCE_NOT_CALIBRATED'

    def __init__(self, *, allow_paid_api=False, key=None, connector=None, audio_enabled=False, max_usd=.10,
                 endpoint_latency_adjustment_level=0):
        if not 0 < max_usd <= .10: raise ValueError('Recording trial budget is capped at $0.10.')
        if type(endpoint_latency_adjustment_level) is not int or not 0 <= endpoint_latency_adjustment_level <= 3:
            raise ValueError('Soniox endpoint adjustment must be an integer from 0 to 3.')
        self.settings=dict(SETTINGS,endpoint_latency_adjustment_level=endpoint_latency_adjustment_level)
        self.allowed=allow_paid_api; self.key=key or os.environ.get('SONIOX_API_KEY','')
        self.connector=connector; self.audio_enabled=audio_enabled; self.verified=False
        self.limit=Decimal(str(max_usd)); self.reserved=Decimal(0); self.lock=Lock(); self.check=None
        self.hosted_budget = None

    def session_settings(self, language):
        return dict(self.settings, language_hints=[session_language(language)])

    def voice_note(self,audio,*,language='en',seconds=60):
        from .live_transcription import transcribe_voice_note
        return transcribe_voice_note(self,audio,seconds=seconds,language=language)

    def readiness(self, language='en'):
        enabled=bool(self.allowed and self.key and self.audio_enabled and self.verified)
        message = ('Soniox live transcription is ready. Audio is processed and discarded; speaker labels can change while words are provisional.'
                   if enabled else 'Soniox needs a server-side API key, paid-call permission and a successful connection check before microphone access.')
        if language == 'ko':
            message = ('한국어 음성 인식이 준비됐어요. 음성은 처리 후 폐기하며, 전사가 확정되기 전에 화자 표시가 바뀔 수 있어요.'
                       if enabled else '마이크를 사용하려면 서버의 Soniox API 키, 유료 호출 권한과 연결 상태를 확인해 주세요.')
        return dict(enabled=enabled,provider=self.mode,display_name='Soniox',accuracy='NOT_ESTABLISHED',
            native_confidence=self.confidence_kind,settings=self.session_settings(language),retention_policy_url=POLICY,
            retention_evidence='PUBLISHED_REALTIME_NO_STORAGE_POLICY',connection_check=self.check,
            message=message)

    def _connect(self, settings=None):
        from websockets.sync.client import connect
        socket=(self.connector or connect)('wss://stt-rt.soniox.com/transcribe-websocket',
            additional_headers={'Authorization':'Bearer '+self.key},open_timeout=12,close_timeout=2,max_size=1_000_000)
        try: socket.send(json.dumps(self.settings if settings is None else settings))
        except Exception:
            socket.close();raise
        return socket

    def verify_retention(self, language='en'):
        """Authenticate a zero-audio stream. Policy evidence is not a server ZDR header."""
        self.verified=False
        if not (self.allowed and self.key and self.audio_enabled): return self.readiness(language)
        socket=None
        try:
            socket=self._connect(self.session_settings(language));socket.send('')
            deadline=monotonic()+12
            while monotonic()<deadline:
                event=json.loads(socket.recv(timeout=max(.01,deadline-monotonic())))
                if (event.get('error_code')==400 and event.get('error_type')=='invalid_request'
                        and event.get('error_message')=='No audio received.'):
                    self.verified=True
                    self.check=dict(status='AUTHENTICATED_ZERO_AUDIO',audio_bytes_sent=0,
                        response='EXPECTED_NO_AUDIO_RECEIVED')
                    break
                if event.get('error_code'): raise ValueError('Provider rejected connection')
                if event.get('finished'):
                    self.verified=True;self.check=dict(status='AUTHENTICATED_ZERO_AUDIO',audio_bytes_sent=0);break
            if not self.verified: raise TimeoutError()
        except Exception:
            self.check=dict(status='SONIOX_CONNECTION_CHECK_FAILED',audio_bytes_sent=0)
        finally:
            if socket: socket.close()
        return self.readiness(language)

    def open_capture(self,session_id,stream_id,speaker,start_ms,speakers,*,duration_limit=MAX_STREAM_MS/1000,
                     language='en'):
        ready = self.readiness(language)
        settings = ready['settings']
        if not ready['enabled']:
            raise SpeechUnavailable(ready['message'],code='SONIOX_NOT_READY')
        reservation=Decimal(str(duration_limit+45))*Decimal('.12')/Decimal(3600)
        receipt = None
        with self.lock:
            if self.reserved+reservation>self.limit: raise SpeechUnavailable('Recording trial budget reached. Restart the test server for another trial.',code='SONIOX_BUDGET_EXHAUSTED')
            if self.hosted_budget:
                from .family.planning_budget import PlanningLimit, usd_micros
                budget, family = self.hosted_budget
                try:
                    receipt = budget.reserve_hosted(family, 'live-speech', usd_micros(reservation))
                except PlanningLimit as exc:
                    raise SpeechUnavailable('The daily allowance for recording has been reached.', code=str(exc)) from None
            self.reserved+=reservation
        socket=None
        try:
            socket=self._connect(settings);began=monotonic()
            def settle(frames):
                spent=min(reservation,Decimal(str(max(frames/SAMPLE_RATE,monotonic()-began)+45))*Decimal('.12')/Decimal(3600))
                with self.lock:self.reserved-=reservation-spent
                if receipt:
                    budget.settle_hosted(family, receipt, spent)
            return SonioxCapture(socket,session_id,stream_id,speaker,start_ms,speakers,
                duration_limit=duration_limit,on_release=settle,settings=settings)
        except Exception:
            if socket:socket.close()
            raise SpeechUnavailable('Could not connect to Soniox. No fallback recognizer was started.',code='SONIOX_CONNECT_FAILED') from None


class SonioxCapture(LiveTranscription):
    clips_final_chunk = True

    def __init__(self,socket,session_id,stream_id,speaker,start_ms,speakers,*,duration_limit,settings,on_release=None):
        super().__init__(None,session_id,stream_id,speaker,start_ms,speakers)
        self.socket=socket;self.settings=dict(settings);self.messages=Queue(maxsize=500);self.done=Event();self.closed=Event()
        self.audio_done=False;self.finished=False;self.error=None;self.duration_limit=duration_limit;self.on_release=on_release
        self.pending=[];self.preview=[];self.identities={};self.endpoints=0;self.token_count=0
        # Soniox labels and token times belong to the socket, not the browser's mic segment.
        self.speaker_namespace=stream_id
        self.previous_frames=0
        self.socket_started=monotonic()
        self.limit_reached=False
        self.hold_until=None
        self.last_keepalive=0
        self.finalized=Event()
        self.final_audio_ms=0;self.total_audio_ms=0
        def receive():
            try:
                while not self.closed.is_set():
                    try:raw=socket.recv(timeout=.25)
                    except TimeoutError:continue
                    event=json.loads(raw)
                    if event.get('error_code'):raise ValueError('Provider error')
                    self.messages.put_nowait(event)
                    if any(t.get('text')=='<fin>' and t.get('is_final') for t in event.get('tokens',[])):
                        self.finalized.set()
                    if event.get('finished'):self.done.set();break
            except Exception:
                if not self.closed.is_set():self.error='SONIOX_CONNECTION_OR_PROTOCOL_ERROR'
                self.done.set()
        self.receiver=Thread(target=receive,daemon=True,name='soniox-stt-receive');self.receiver.start()

    def accept(self,audio):
        if self.closed.is_set() or self.audio_done or self.hold_until is not None or self.limit_reached:
            raise SpeechUnavailable('The microphone segment is closed.')
        self.last_activity=monotonic()
        remaining=round(SAMPLE_RATE*self.duration_limit)-self.previous_frames-self.frames
        accepted=min(len(audio)//2,max(0,remaining))
        # Flush the in-flight packet at the wall deadline. The sample cap still
        # applies across pauses, and the caller finishes the socket on this response.
        if accepted:
            try:self.socket.send(bytes(memoryview(audio)[:accepted*2]))
            except Exception:raise SpeechUnavailable('Audio could not be sent to Soniox.',code='SONIOX_SEND_FAILED') from None
        self.frames+=accepted
        self.limit_reached=accepted>=remaining or self.last_activity-self.socket_started>=self.duration_limit
        return self.poll_events()

    def _token(self, token):
        if not isinstance(token,dict) or type(token.get('is_final')) is not bool or not isinstance(token.get('text'),str):
            raise ValueError('Invalid token')
        text=token['text']
        if len(text)>4000:raise ValueError('Token too large')
        if text in ('<end>','<fin>'):return dict(token)
        a,b=token.get('start_ms'),token.get('end_ms')
        offset=round(self.previous_frames*1000/SAMPLE_RATE)
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (a,b)) or not max(0,offset-1)<=a<=b<=offset+self.frames/16+500:
            raise ValueError('Invalid token timing')
        a,b=max(0,a-offset),max(0,b-offset)
        confidence=token.get('confidence')
        if confidence is not None and (type(confidence) not in (int,float) or not math.isfinite(confidence) or not 0<=confidence<=1):
            raise ValueError('Invalid token confidence')
        speaker=token.get('speaker')
        if speaker is not None and (not isinstance(speaker,(int,str)) or not re.fullmatch(r'\d{1,2}',str(speaker))):
            raise ValueError('Invalid speaker label')
        return dict(text=text,is_final=token['is_final'],start_ms=round(a),end_ms=round(b),
                    confidence=confidence,speaker=str(speaker) if speaker is not None else None)

    def _groups(self,tokens):
        groups=[]
        for token in tokens:
            if not token['text']:continue
            sid=token['speaker']
            # Untimed punctuation never creates a new voice. Never merge lexical tokens across voices.
            if groups and not re.search(r'\w',token['text']) and sid is None:sid=groups[-1][0]['speaker']
            token=dict(token,speaker=sid)
            if not groups or sid!=groups[-1][0]['speaker'] or token['end_ms']-groups[-1][0]['start_ms']>20000:
                groups.append([])
            groups[-1].append(token)
        return [g for g in groups if ''.join(t['text'] for t in g).strip()]

    def _event(self,group,old,final):
        text=''.join(t['text'] for t in group).strip()
        if len(text)>4000:raise ValueError('Segment too large')
        native=group[0]['speaker'];sid=None
        if native is not None:
            if native not in self.identities:self.identities[native]=len(self.speakers.profiles)
            sid=self.speaker_namespace+':speaker:'+str(self.identities[native])
            self.speakers.profiles.setdefault(sid,dict(vector=None,role='OTHER',frames=0))
        role=self.speakers.profiles[sid]['role'] if sid and self.speaker=='AUTO' else self.speaker
        if role in ('AUTO','UNKNOWN'):role='OTHER' if sid else 'UNKNOWN'
        words=[];spans=[];offset=0;joined=''
        for token in group:
            joined+=token['text'];spans.append((offset,len(joined),token));offset=len(joined)
        for match in re.finditer(r"[\w]+(?:['’][\w]+)*",joined):
            pieces=[t for a,b,t in spans if a<match.end() and b>match.start()]
            confidence=[t['confidence'] for t in pieces]
            words.append(dict(text=match.group(),start_ms=self.start_ms+min(t['start_ms'] for t in pieces),
                end_ms=self.start_ms+max(t['end_ms'] for t in pieces),
                confidence=min(confidence) if all(c is not None for c in confidence) else None))
        return dict(schema_version=SCHEMA_VERSION,session_id=self.session_id,event_id=uuid4().hex,
            event_type='TRANSCRIPT_FINAL' if final else 'TRANSCRIPT_PARTIAL',
            turn_id=old['turn_id'] if old else uuid4().hex,transcript_version=old['transcript_version']+1 if old else 1,
            text=text,speaker=role,speaker_id=sid,role_source='PROVIDER' if sid else 'UNASSIGNED' if role=='UNKNOWN' else 'MANUAL_INPUT',
            source=SOURCE,input_kind='ADULT_AUDIO',timing_source='STREAM_SAMPLE_CLOCK',
            start_ms=self.start_ms+min(t['start_ms'] for t in group),end_ms=self.start_ms+max(t['end_ms'] for t in group),
            asr_confidence=None,speaker_confidence=None,overlap_ms=None,word_timings=words)

    def _publish(self,tokens,final=False):
        rows=[];updates=[]
        for i,group in enumerate(self._groups(tokens)):
            old=self.preview[i] if i<len(self.preview) else None
            event=self._event(group,old,final)
            if old and not final and all(event[k]==old[k] for k in ('text','speaker_id','speaker','start_ms','end_ms','word_timings')):
                rows.append(old);continue
            rows.append(event);updates.append(deepcopy(event))
        for old in self.preview[len(rows):]:
            updates.append(dict(old,event_id=uuid4().hex,event_type='TRANSCRIPT_RETRACTED',transcript_version=old['transcript_version']+1))
        # Compare independent provider frames. Polling the same buffered frame twice
        # cannot turn an unstable word into a draft. A final always resets the hint.
        self.stable_preview = None
        if not final and self.preview and rows:
            old, new = self.preview[-1], rows[-1]
            if (old['turn_id'] == new['turn_id'] and old['speaker_id'] == new['speaker_id']
                    and new['speaker'] == 'CHILD' and old['text'] == new['text']):
                self.stable_preview = (new['turn_id'], new['text'])
        self.preview=[] if final else rows
        return updates

    def preparation_hint(self):
        """Read the confirmed token prefix of the latest open child segment."""
        if not self.pending or not self.preview or self.preview[-1]['speaker'] != 'CHILD':
            return None
        turn = self.preview[-1]
        for group in self._groups(self.pending):
            speaker = self.identities.get(group[0]['speaker'])
            start = self.start_ms + min(token['start_ms'] for token in group)
            if speaker is None or turn['speaker_id'] != self.speaker_namespace + ':speaker:' + str(speaker):
                continue
            if start != turn['start_ms']:
                continue
            prefix = ''.join(token['text'] for token in group).strip()
            if turn['text'].startswith(prefix):
                return turn['turn_id'], prefix
        return None

    def poll_events(self):
        if self.error:raise SpeechUnavailable('The Soniox stream failed. Stop and export this trial before restarting.',code=self.error)
        updates=[]
        try:
            while True:
                try:event=self.messages.get_nowait()
                except Empty:break
                tokens=event.get('tokens',[])
                if not isinstance(tokens,list) or len(tokens)>2000:raise ValueError('Invalid token list')
                provisional=[]
                for token in tokens:
                    token=self._token(token)
                    if token['text'] in ('<end>','<fin>'):
                        if token['is_final']:
                            updates.extend(self._publish(self.pending,True));self.pending=[];self.endpoints+=1
                        continue
                    if token['is_final']:
                        self.pending.append(token);self.token_count+=1
                    else:provisional.append(token)
                if len(self.pending)>2000 or self.token_count>30000:raise ValueError('Token limit reached')
                for name,attr in [('final_audio_proc_ms','final_audio_ms'),('total_audio_proc_ms','total_audio_ms')]:
                    value=event.get(name)
                    if type(value) in (int,float) and math.isfinite(value):setattr(self,attr,max(0,round(value)))
                if event.get('finished'):
                    if not self.audio_done or provisional:raise ValueError('Unexpected or incomplete finish')
                    updates.extend(self._publish(self.pending,True));self.pending=[];self.finished=True
                else:
                    # Long uninterrupted speech can commit already-final evidence without forcing the provider.
                    if self.pending and self.pending[-1]['end_ms']-self.pending[0]['start_ms']>=20000:
                        updates.extend(self._publish(self.pending,True));self.pending=[]
                    updates.extend(self._publish(self.pending+provisional))
        except (ValueError,TypeError,KeyError):
            self.error='SONIOX_INVALID_TRANSCRIPT';raise SpeechUnavailable('Soniox returned an invalid or incomplete transcript.',code=self.error) from None
        return updates

    def finish(self):
        if not self.audio_done:
            self.audio_done=True
            try:self.socket.send('')
            except Exception:raise SpeechUnavailable('Could not finish the Soniox stream.',code='SONIOX_FINISH_FAILED') from None
        if not self.done.wait(12):raise SpeechUnavailable('Soniox finalization timed out.',code='SONIOX_FINISH_TIMEOUT')
        updates=self.poll_events()
        if not self.finished:raise SpeechUnavailable('Soniox did not confirm completion.',code='SONIOX_INCOMPLETE')
        return updates

    def suspend(self):
        """Flush pre-pause evidence. Only a provider <fin> permits a new microphone epoch."""
        self.finalized.clear()
        if self.frames:
            try:self.socket.send(json.dumps({'type':'finalize'}))
            except Exception:raise SpeechUnavailable('Could not finalize speech before the pause.') from None
            if not self.finalized.wait(4):
                raise SpeechUnavailable('Soniox did not confirm the words before the pause.',code='SONIOX_PAUSE_TIMEOUT')
        events=self.poll_events()
        if self.pending or self.preview:
            raise SpeechUnavailable('Unfinished speech at the pause.',code='SONIOX_PAUSE_INCOMPLETE')
        now=monotonic()
        self.hold_until=min(now+PAUSE_GRACE_SECONDS,self.socket_started+self.duration_limit)
        self.last_keepalive=now
        self.last_digest=self.last_response=None
        return events

    def keep_suspended(self):
        now=monotonic()
        if (self.hold_until is None or now>=self.hold_until or self.closed.is_set()
                or self.error or self.done.is_set()):return False
        if now-self.last_keepalive>=KEEPALIVE_INTERVAL_SECONDS:
            try:self.socket.send(json.dumps({'type':'keepalive'}))
            except Exception:return False
            self.last_keepalive=now
        return True

    def resume(self,stream_id,start_ms):
        self.previous_frames+=self.frames
        self.stream_id=stream_id
        self.start_ms=start_ms
        self.frames=self.next_sequence=0
        self.last_digest=self.last_response=None
        self.last_activity=monotonic()
        self.hold_until=None

    def retract(self):return self._publish([])

    def release(self):
        if self.closed.is_set():return
        self.closed.set()
        try:self.socket.close()
        except Exception:pass
        self.receiver.join(timeout=1)
        while True:
            try:self.messages.get_nowait()
            except Empty:break
        self.pending.clear();self.preview.clear();self.identities.clear();self.last_response=None;self.last_digest=None
        if self.on_release:self.on_release(self.previous_frames+self.frames);self.on_release=None

    def status(self):
        offset=round(self.previous_frames*1000/SAMPLE_RATE)
        return dict(super().status(),provider='SONIOX_STT_LIVE_SERVICE',settings=dict(self.settings),
            asr_confidence=None,confidence_kind='NATIVE_TOKEN_CONFIDENCE_NOT_CALIBRATED',
            attribution='SESSION_LOCAL_PROVIDER_IDS',speaker_namespace=self.speaker_namespace,
            final_audio_proc_ms=max(0,self.final_audio_ms-offset),
            total_audio_proc_ms=max(0,self.total_audio_ms-offset),endpoint_count=self.endpoints,
            quality='UNMEASURED',audio_retention='BOUNDED_REQUEST_BUFFERS_ONLY')
