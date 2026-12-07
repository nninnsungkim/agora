"""Selected xAI transport, currently restricted to licensed public adult validation.

No ASR confidence is invented from turn-end confidence. No automatic retry/fallback.
Continuous microphone integration and family-audio clearance remain pending.
"""
import asyncio
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from io import BytesIO
import json
import math
import os
from threading import Lock
from time import perf_counter
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from uuid import uuid4
import wave

from .speech_errors import SpeechProviderError

MODEL='grok-voice-transcribe-2.0'
PUBLIC_AUDIO='PUBLIC_LICENSED_ADULT_AUDIO'
SETTINGS=dict(model=MODEL,language='en',diarize='true',filler_words='true',format='false',vad_threshold='0.08')


class SpeechBudget:
    """Conservative audio-rate reservation; an estimate, not the provider's billing ledger."""
    def __init__(self,max_usd=.10,max_calls=10,on_reserve=None):
        self.limit=Decimal(str(max_usd));self.max_calls=max_calls;self.reservations=[]
        self.lock=Lock();self.on_reserve=on_reserve
        if not Decimal('0')<self.limit<=Decimal('.10') or not 1<=max_calls<=10:
            raise ValueError('This experiment is capped at $0.10 and ten attempts.')

    def reserve(self,mode,seconds):
        if mode not in ('REST','STREAM') or not math.isfinite(seconds) or not 0<seconds<=190:
            raise ValueError('Invalid budget reservation.')
        # Include a 45-second connection/drain allowance for streaming; do not refund failures.
        billed=Decimal(str(seconds+(45 if mode=='STREAM' else 0)))
        amount=billed*(Decimal('.20') if mode=='STREAM' else Decimal('.10'))/3600
        with self.lock:
            used=sum((Decimal(r['reserved_usd']) for r in self.reservations),Decimal(0))
            if len(self.reservations)>=self.max_calls or used+amount>self.limit:
                raise SpeechProviderError('XAI_EXPERIMENT_BUDGET_EXHAUSTED')
            row=dict(attempt=len(self.reservations)+1,mode=mode,audio_seconds=seconds,reserved_usd=str(amount))
            self.reservations.append(row)
            if self.on_reserve: self.on_reserve(deepcopy(self.reservations))
            return row['attempt']


def _pcm(audio):
    if not 44<=len(audio)<=6_100_000: raise ValueError('Provide a bounded WAV recording.')
    try:
        with wave.open(BytesIO(audio),'rb') as w:
            if (w.getframerate(),w.getnchannels(),w.getsampwidth(),w.getcomptype())!=(16000,1,2,'NONE'):
                raise ValueError('Expected mono 16kHz PCM16 WAV.')
            count=w.getnframes();duration=count/16000
            if not .1<=duration<=190: raise ValueError('Audio must be 0.1–190 seconds.')
            pcm=bytearray(w.readframes(count))
            if len(pcm)!=count*2:
                pcm[:]=b'\0'*len(pcm);pcm.clear();raise ValueError('Truncated WAV.')
            return pcm,duration
    except (wave.Error,EOFError) as exc:
        raise ValueError('Unreadable WAV.') from exc


def _zdr(headers):
    value=headers.get('x-zero-data-retention') if headers is not None else None
    return value.lower() if isinstance(value,str) and value.lower() in ('true','false') else 'UNKNOWN'


def validated_words(words,duration):
    if not isinstance(words,list) or len(words)>10000: raise SpeechProviderError('XAI_INVALID_WORDS')
    result=[]
    for word in words:
        if not isinstance(word,dict) or not isinstance(word.get('text'),str) or len(word['text'])>200:
            raise SpeechProviderError('XAI_INVALID_WORD')
        start,end=word.get('start'),word.get('end');speaker=word.get('speaker')
        if any(type(v) not in (float,int) or not math.isfinite(v) for v in (start,end)) or not 0<=start<=end<=duration+.5:
            raise SpeechProviderError('XAI_INVALID_WORD_TIMES')
        if speaker is not None and (type(speaker) is not int or not 0<=speaker<=1000):
            raise SpeechProviderError('XAI_INVALID_SPEAKER')
        result.append(deepcopy(word))
    return result


class LockedWords:
    """Reconcile overlapping/cumulative final word spans without appending duplicate text."""
    def __init__(self): self.words=[];self.revisions=0;self.utterances={}

    def utterance(self,event,words):
        if not words: return
        start=event.get('start',min(w['start'] for w in words))
        if type(start) not in (int,float) or not math.isfinite(start): raise SpeechProviderError('XAI_INVALID_UTTERANCE_TIME')
        # Complete utterance text and its word sequence are authoritative. Word
        # timestamps can overlap/regress and must not reorder the spoken text.
        self.utterances[round(start*1000)]=dict(text=event['text'],words=deepcopy(words))

    def update(self,words):
        if not words: return
        start=min(w['start'] for w in words);end=max(w['end'] for w in words)
        def outside(w):
            return (w['end']<=start or w['start']>=end) and not (w['start']==start and w['end']==end)
        new=sorted([w for w in self.words if outside(w)]+deepcopy(words),
            key=lambda w:(w['start'],w['end'],w.get('speaker') if w.get('speaker') is not None else -1))
        if new!=self.words: self.revisions+=1;self.words=new


def finish_stream(event,ledger,duration):
    """Actual API may send an empty completion flush after locked utterances.

    Preserve the raw flush separately; only finalized word spans may supply text.
    A non-empty completion may be a tail, so reconcile its timed span as well.
    """
    if not isinstance(event.get('text'),str): raise SpeechProviderError('XAI_INVALID_FINAL')
    incoming=validated_words(event.get('words',[]),duration)
    ledger.update(incoming)
    assembled=' '.join(w['text'] for w in ledger.words if w['text'].strip())
    if ledger.utterances and not event['text'].strip() and not incoming:
        from .voice_benchmark import tokens
        packets=[v for _,v in sorted(ledger.utterances.items())]
        native=' '.join(p['text'] for p in packets)
        if Counter(tokens(native))!=Counter(tokens(assembled)):
            raise SpeechProviderError('XAI_FINAL_WORD_COVERAGE_MISMATCH')
        return native,[w for p in packets for w in p['words']],'NATIVE_UTTERANCE_FINALS'
    if not event['text'].strip():
        return assembled,deepcopy(ledger.words),'LOCKED_WORD_TIMELINE' if assembled else 'EMPTY_FINAL'
    if not ledger.words: return event['text'],[],'FINAL_TEXT_WITHOUT_WORD_TIMINGS'
    from .voice_benchmark import tokens
    if not incoming and tokens(event['text'])!=tokens(assembled):
        raise SpeechProviderError('XAI_UNTIMED_FINAL_TEXT_MISMATCH')
    return assembled,deepcopy(ledger.words),'RECONCILED_LOCKED_WORD_TIMELINE'


def replay_stream_events(events,duration):
    """Reparse recorded real responses, never make a model request or promote interims."""
    ledger=LockedWords();final=None
    for record in events:
        event=record['event']
        if event['type']=='transcript.partial' and event.get('is_final') is True:
            words=validated_words(event.get('words',[]),duration)
            ledger.update(words)
            if event.get('speech_final') is True: ledger.utterance(event,words)
        elif event['type']=='transcript.done':
            text,words,source=finish_stream(event,ledger,duration)
            final=dict(provider_response=deepcopy(event),text=text,words=words,events=events,
                text_source=source,asr_confidence=None,confidence_kind='NOT_PROVIDED_UNCALIBRATED')
    if final is None: raise SpeechProviderError('XAI_STREAM_ENDED_WITHOUT_DONE')
    return final


class _XAIBase:
    def __init__(self,*,allow_paid_api=False,allow_public_audio_upload=False,key=None,budget=None):
        if not allow_paid_api or not allow_public_audio_upload:
            raise ValueError('Explicit paid API and public-audio upload opt-ins are required.')
        self._key=key if key is not None else os.environ.get('XAI_API_KEY','')
        if not isinstance(self._key,str) or not self._key.strip(): raise ValueError('XAI_API_KEY is required.')
        self.budget=budget or SpeechBudget();self.telemetry=[]

    def _scope(self,input_kind):
        if input_kind!=PUBLIC_AUDIO:
            raise ValueError('This experimental adapter accepts licensed public adult audio only; family-audio retention is not verified.')


class XAIFileSpeech(_XAIBase):
    mode='XAI_STT_REST'

    def transcribe(self,audio,*,input_kind):
        self._scope(input_kind);pcm,duration=_pcm(audio)
        pcm[:]=b'\0'*len(pcm);pcm.clear()
        body=bytearray();boundary='agora'+uuid4().hex;request=None
        trace=dict(model=MODEL,transport=self.mode,audio_seconds=duration,zdr_header='UNKNOWN',settings=dict(SETTINGS))
        started=perf_counter()
        try:
            for name,value in SETTINGS.items():
                body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
            body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="public-adult.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode())
            body.extend(audio);body.extend(f'\r\n--{boundary}--\r\n'.encode())
            request=Request('https://api.x.ai/v1/stt',data=body,headers={
                'Authorization':'Bearer '+self._key,'Content-Type':'multipart/form-data; boundary='+boundary})
            trace['attempt']=self.budget.reserve('REST',duration)
            with urlopen(request,timeout=60) as response:
                trace['zdr_header']=_zdr(response.headers)
                raw=response.read(2_000_001)
            if len(raw)>2_000_000: raise SpeechProviderError('XAI_RESPONSE_TOO_LARGE')
            payload=json.loads(raw)
            if not isinstance(payload,dict) or not isinstance(payload.get('text'),str):
                raise SpeechProviderError('XAI_INVALID_RESPONSE')
            words=validated_words(payload.get('words',[]),duration)
            trace['status']='COMPLETED' if payload['text'].strip() else 'EMPTY_TRANSCRIPT'
            return dict(provider_response=payload,text=payload['text'],words=words,asr_confidence=None,
                confidence_kind='NOT_PROVIDED_UNCALIBRATED',telemetry=trace)
        except HTTPError as exc:
            trace.update(error='XAI_HTTP_'+str(exc.code),zdr_header=_zdr(exc.headers))
            exc.close();raise SpeechProviderError(trace['error']) from None
        except SpeechProviderError as exc:
            trace['error']=str(exc);raise
        except (URLError,TimeoutError,OSError):
            trace['error']='XAI_CONNECTION_ERROR';raise SpeechProviderError(trace['error']) from None
        except (ValueError,TypeError):
            trace['error']='XAI_INVALID_RESPONSE';raise SpeechProviderError(trace['error']) from None
        finally:
            body[:]=b'\0'*len(body);body.clear()
            if request is not None: request.data=None
            trace['elapsed_ms']=round((perf_counter()-started)*1000,3);self.telemetry.append(trace)


class XAIStreamingSpeech(_XAIBase):
    mode='XAI_STT_REALTIME_WEBSOCKET'

    def __init__(self,*,connector=None,clock=perf_counter,sleeper=asyncio.sleep,filler_words=True,**kwargs):
        super().__init__(**kwargs)
        if type(filler_words) is not bool: raise ValueError('filler_words must be a boolean.')
        self.filler_words='true' if filler_words else 'false'
        if connector is None:
            try:
                from websockets.asyncio.client import connect
            except ImportError:
                raise SpeechProviderError('Install requirements-voice.txt in the active Python environment.') from None
            connector=connect
        self.connector=connector;self.clock=clock;self.sleep=sleeper

    def transcribe(self,audio,*,input_kind,on_event=None):
        return asyncio.run(self.transcribe_async(audio,input_kind=input_kind,on_event=on_event))

    async def transcribe_async(self,audio,*,input_kind,on_event=None):
        self._scope(input_kind);pcm,duration=_pcm(audio)
        settings=dict(SETTINGS,filler_words=self.filler_words,sample_rate='16000',encoding='pcm',interim_results='true',
            endpointing='400',smart_turn='0.5',smart_turn_timeout='1000')
        trace=dict(model=MODEL,transport=self.mode,audio_seconds=duration,settings=settings,zdr_header='UNKNOWN',
            partial_events=0,chunk_final_events=0,utterance_final_events=0,real_time_paced=True)
        began=self.clock();sender=None;ledger=LockedWords();audio_done=False;sent=0;events=[]
        try:
            trace['attempt']=self.budget.reserve('STREAM',duration)
            async with self.connector('wss://api.x.ai/v1/stt?'+urlencode(settings),
                    additional_headers={'Authorization':'Bearer '+self._key},open_timeout=15,close_timeout=2,max_size=2_000_000) as ws:
                trace['zdr_header']=_zdr(getattr(getattr(ws,'response',None),'headers',None))
                ready=json.loads(await asyncio.wait_for(ws.recv(),15))
                if ready.get('type')!='transcript.created': raise SpeechProviderError('XAI_STREAM_NOT_READY')
                epoch=self.clock();trace['ready_ms']=round((epoch-began)*1000,3)
                async def send_audio():
                    nonlocal sent,audio_done
                    for offset in range(0,len(pcm),3200):
                        end=min(len(pcm),offset+3200)
                        delay=epoch+end/32000-self.clock()
                        if delay>0: await self.sleep(delay)
                        await ws.send(bytes(pcm[offset:end]));sent=end
                    await ws.send(json.dumps({'type':'audio.done'}));audio_done=True
                sender=asyncio.create_task(send_audio())
                deadline=epoch+duration+30;response_bytes=0
                while self.clock()<deadline:
                    if sender.done():
                        error=sender.exception()
                        if error is not None: raise SpeechProviderError('XAI_AUDIO_SEND_FAILED')
                    try: raw=await asyncio.wait_for(ws.recv(),min(1,max(.01,deadline-self.clock())))
                    except asyncio.TimeoutError: continue
                    response_bytes+=len(raw)
                    if response_bytes>20_000_000 or len(events)>5000: raise SpeechProviderError('XAI_STREAM_TOO_LARGE')
                    event=json.loads(raw);kind=event.get('type')
                    if kind=='error': raise SpeechProviderError('XAI_STREAM_PROVIDER_ERROR')
                    if event.get('channel_index') not in (None,0): raise SpeechProviderError('XAI_UNEXPECTED_CHANNEL')
                    record=dict(received_ms=round((self.clock()-epoch)*1000,3),audio_sent_ms=sent/32,
                        event=event)
                    events.append(record)
                    if kind=='transcript.partial':
                        if not isinstance(event.get('text'),str): raise SpeechProviderError('XAI_INVALID_PARTIAL_TEXT')
                        if type(event.get('is_final')) is not bool or type(event.get('speech_final')) is not bool:
                            raise SpeechProviderError('XAI_INVALID_FINAL_FLAGS')
                        if event['speech_final'] and not event['is_final']: raise SpeechProviderError('XAI_INVALID_FINAL_FLAGS')
                        words=validated_words(event.get('words',[]),duration)
                        if event['is_final']:
                            ledger.update(words)
                            if event['speech_final']: ledger.utterance(event,words)
                            key='utterance_final_events' if event['speech_final'] else 'chunk_final_events'
                            trace[key]+=1
                        else: trace['partial_events']+=1
                        if words:
                            record['provider_word_end_to_receipt_ms']=round(record['received_ms']-max(w['end'] for w in words)*1000,3)
                    if on_event: on_event(deepcopy(record))
                    if kind=='transcript.done':
                        if not audio_done: raise SpeechProviderError('XAI_DONE_BEFORE_AUDIO_END')
                        text,words,text_source=finish_stream(event,ledger,duration)
                        trace.update(status='COMPLETED' if text.strip() else 'EMPTY_TRANSCRIPT',
                            word_ledger_revisions=ledger.revisions)
                        return dict(provider_response=event,text=text,words=words,events=events,text_source=text_source,
                            asr_confidence=None,confidence_kind='NOT_PROVIDED_UNCALIBRATED',telemetry=trace)
                raise SpeechProviderError('XAI_STREAM_FINAL_TIMEOUT')
        except SpeechProviderError as exc:
            trace['error']=str(exc);raise
        except Exception as exc:
            status=getattr(getattr(exc,'response',None),'status_code',None)
            trace['error']='XAI_HTTP_'+str(status) if isinstance(status,int) else 'XAI_STREAM_CONNECTION_OR_PROTOCOL_ERROR'
            trace['error_type']=type(exc).__name__
            raise SpeechProviderError(trace['error']) from None
        finally:
            if sender is not None:
                sender.cancel();await asyncio.gather(sender,return_exceptions=True)
            pcm[:]=b'\0'*len(pcm);pcm.clear()
            trace['elapsed_ms']=round((self.clock()-began)*1000,3);self.telemetry.append(trace)


def final_turn_events(result,session_id,role_resolver=None):
    """Bridge a completed public benchmark transcript into existing versioned events.

    This is not a microphone adapter. Public adult voices default to OTHER, not
    fabricated parent/child identities. No undocumented quality score is supplied.
    """
    from .guided_events import SCHEMA_VERSION
    from .voice_benchmark import tokens
    words=result['words']
    if not words and result['text'].strip(): raise SpeechProviderError('XAI_FINAL_WORDS_MISSING')
    if tokens(result['text'])!=tokens(' '.join(w['text'] for w in words)):
        raise SpeechProviderError('XAI_TEXT_WORD_MISMATCH')
    if any(w.get('speaker') is None for w in words): raise SpeechProviderError('XAI_DIARIZATION_MISSING')
    groups=[]
    for word in words:
        if not word['text'].strip(): continue
        if (not groups or word['speaker']!=groups[-1][-1]['speaker'] or
                word['start']-groups[-1][-1]['end']>.7 or word['end']-groups[-1][0]['start']>20):
            groups.append([])
        groups[-1].append(word)
    events=[]
    for i,group in enumerate(groups):
        sid=f'xai-{session_id}-{group[0]["speaker"]}'
        role=role_resolver(sid) if role_resolver else 'OTHER'
        if role not in ('PARENT','CHILD','OTHER'): raise ValueError('Invalid automatic role hypothesis.')
        events.append(dict(schema_version=SCHEMA_VERSION,session_id=session_id,event_id=f'{session_id}:xai:{i}',
            event_type='TRANSCRIPT_FINAL',turn_id=f'xai-turn-{i}',transcript_version=1,
            text=' '.join(w['text'] for w in group),speaker=role,speaker_id=sid,role_source='PROVIDER',
            source='XAI_GROK_VOICE_TRANSCRIBE_2',input_kind='ADULT_AUDIO',timing_source='CLIENT_AUDIO',
            start_ms=round(min(w['start'] for w in group)*1000),end_ms=round(max(w['end'] for w in group)*1000),
            asr_confidence=None,speaker_confidence=None,overlap_ms=None,
            word_timings=[dict(text=w['text'],start_ms=round(w['start']*1000),end_ms=round(w['end']*1000),confidence=None) for w in group]))
    return events
