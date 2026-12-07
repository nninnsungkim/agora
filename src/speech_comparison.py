"""Bounded, same-input xAI/Moonshine rehearsal. Outputs never become coaching evidence."""
from copy import deepcopy
from hashlib import sha256
import math
from queue import Queue, Empty
from threading import Event, Lock, Thread
from time import monotonic, process_time

from .live_transcription import LiveTranscription, SAMPLE_RATE
from .speech_errors import SpeechUnavailable


class ComparisonSpeech:
    mode = 'XAI_MOONSHINE_COMPARISON'
    confidence_kind = 'COMPARISON_NOT_COACHING_EVIDENCE'

    def __init__(self, xai, moonshine):
        self.xai, self.moonshine = xai, moonshine
        self.session_id = None
        self.captures = []

    def readiness(self):
        ready = self.xai.readiness()
        return dict(ready, enabled=ready['enabled'] and self.moonshine.model is not None, provider=self.mode, comparison=True,
                    local_ready=self.moonshine.model is not None, accuracy='NOT_ESTABLISHED')

    def verify_retention(self):
        self.xai.verify_retention()
        if self.xai.readiness()['enabled']:
            self.moonshine.prepare()
        return self.readiness()

    def open_capture(self, session_id, stream_id, speaker, start_ms, speakers):
        if any(not c.released for c in self.captures):
            raise SpeechUnavailable('The previous capture is still closing. Please wait.')
        # Load local assets before connecting or accepting any microphone samples.
        local = self.moonshine.open_capture(session_id, stream_id, speaker, start_ms, speakers)
        try:
            cloud = self.xai.open_capture(session_id, stream_id, speaker, start_ms, speakers)
        except Exception:
            local.release()
            raise
        if self.session_id != session_id:
            self.captures.clear()
            self.session_id = session_id
        capture = ComparisonCapture({'xai': cloud, 'moonshine': local}, session_id, stream_id, start_ms)
        self.captures.append(capture)
        return capture

    def clear_comparison(self, session_id):
        if self.session_id != session_id:
            return
        for capture in self.captures:
            capture.release()
            with capture.lock:
                capture.discard_results = True
                for rows in capture.rows.values():
                    rows.clear()
        self.captures.clear()
        self.session_id = None

    def comparison_view(self, session_id):
        if session_id != self.session_id:
            return dict(providers={}, audio_seconds=0)
        snapshots = [c.snapshot() for c in self.captures]
        providers = {}
        for name in ('xai', 'moonshine'):
            runs = [s['providers'][name] for s in snapshots]
            rows = [r for run in runs for r in run['turns']]
            delays = sorted(r['final_delay_ms'] for r in rows if r.get('final_delay_ms') is not None)
            providers[name] = dict(turns=rows[-300:], status=runs[-1]['status'],
                processed_seconds=round(sum(r['processed_seconds'] for r in runs), 2),
                backlog_seconds=runs[-1]['backlog_seconds'], max_backlog_seconds=max(r['max_backlog_seconds'] for r in runs),
                final_delay_median_ms=delays[len(delays)//2] if delays else None)
        complete = bool(snapshots) and all(s['complete'] for s in snapshots)
        errors = [dict(stream_id=c.stream_id,code=s['failure']) for c,s in zip(self.captures,snapshots) if s['failure']]
        return dict(providers=providers, audio_seconds=round(sum(s['audio_seconds'] for s in snapshots),2),
            identical_input=all(s['identical_input'] for s in snapshots),
            comparison_status='COMPLETE' if complete else 'INCOMPLETE' if errors or any(s['cancelled'] for s in snapshots) else 'IN_PROGRESS',
            errors=errors,
            app_cpu_core_percent=snapshots[-1]['app_cpu_core_percent'],
            rms_dbfs=snapshots[-1]['rms_dbfs'], clipped_percent=snapshots[-1]['clipped_percent'],
            peak_chunk_rms_dbfs=max(s['peak_chunk_rms_dbfs'] for s in snapshots),
            arrival_lag_ms=snapshots[-1]['arrival_lag_ms'],max_arrival_lag_ms=max(s['max_arrival_lag_ms'] for s in snapshots),
            accuracy='NOT_SCORED_NO_REFERENCE',
            timing_method='SERVER_AUDIO_CLOCK_TO_FINAL_RECEIPT_ESTIMATE_NOT_DEVICE_RENDER',
            captures=[dict(stream_id=c.stream_id, **{n:s['providers'][n]['sha256'] for n in ('xai','moonshine')})
                      for c,s in zip(self.captures,snapshots)])


class ComparisonCapture(LiveTranscription):
    def __init__(self, children, session_id, stream_id, start_ms):
        super().__init__(None, session_id, stream_id, 'AUTO', start_ms)
        self.children = children
        self.lock = Lock()
        self.abort = Event()
        self.done = {n: Event() for n in children}
        self.queues = {n: Queue(maxsize=128) for n in children}
        self.rows = {n: {} for n in children}
        self.stats = {n: dict(frames=0, pending=0, maximum=0, status='LISTENING', digest=sha256()) for n in children}
        self.started = monotonic()
        self.cpu_started = process_time()
        self.audio_origin = None
        self.ended = None
        self.cpu_ended = None
        self.finishing = False
        self.failure = None
        self.discard_results = False
        self.energy = self.clipped = 0
        self.peak_chunk_rms = 0
        self.arrival_lag_ms = self.max_arrival_lag_ms = 0
        self.final_timeout = 20
        self.threads = {}
        for name in children:
            thread = Thread(target=self.work, args=(name,), daemon=True, name='compare-'+name)
            self.threads[name] = thread
            thread.start()

    @property
    def released(self):
        return all(e.is_set() for e in self.done.values())

    def collect(self, name, events):
        if not events:
            return
        if not isinstance(events, list):
            events = [events]
        with self.lock:
            if self.discard_results:
                return
            for event in events:
                tid = event['turn_id']
                old = self.rows[name].get(tid)
                if event['event_type'] == 'TRANSCRIPT_RETRACTED':
                    if old and not old['final']:
                        del self.rows[name][tid]
                    continue
                final = event['event_type'] in ('TRANSCRIPT_FINAL', 'TRANSCRIPT_CORRECTED')
                delay = None
                if final and self.audio_origin is not None:
                    delay = round((event.get('received_monotonic',monotonic())-self.audio_origin)*1000
                                  -(event['end_ms']-self.start_ms))
                    if delay < 0:
                        delay = None
                self.rows[name][tid] = dict(turn_id=tid, text=event['text'], final=final,
                    speaker_id=event.get('speaker_id'), speaker_spans=deepcopy(event.get('speaker_spans',[])),
                    start_ms=event['start_ms'], end_ms=event['end_ms'],
                    final_delay_ms=old['final_delay_ms'] if old and old['final'] else delay)
                if len(self.rows[name]) > 300:
                    del self.rows[name][next(iter(self.rows[name]))]

    def work(self, name):
        child = self.children[name]
        queue = self.queues[name]
        try:
            while not self.abort.is_set():
                try:
                    audio = queue.get(timeout=.05)
                except Empty:
                    self.collect(name, child.poll_events())
                    continue
                if audio is None:
                    self.collect(name, child.finish())
                    with self.lock:
                        self.stats[name]['status'] = 'COMPLETE'
                    break
                try:
                    self.collect(name, child.accept(audio))
                    with self.lock:
                        stat = self.stats[name]
                        stat['digest'].update(audio)
                        stat['frames'] += len(audio)//2
                        stat['pending'] -= len(audio)
                finally:
                    audio[:] = b'\0' * len(audio)
                    audio.clear()
        except Exception as exc:
            with self.lock:
                self.failure = getattr(exc, 'code', 'COMPARISON_PROVIDER_FAILED')
                self.stats[name]['status'] = 'ERROR'
            self.abort.set()
        finally:
            try:
                child.release()
            finally:
                while True:
                    try:
                        audio = queue.get_nowait()
                    except Empty:
                        break
                    if audio is not None:
                        audio[:] = b'\0' * len(audio)
                        audio.clear()
                with self.lock:
                    if self.stats[name]['status'] == 'LISTENING':
                        self.stats[name]['status'] = 'CANCELLED'
                    self.stats[name]['pending'] = 0
                self.done[name].set()

    def accept(self, audio):
        if self.finishing or self.abort.is_set():
            raise SpeechUnavailable('The comparison capture is closed.')
        with self.lock:
            if any(s['pending'] + len(audio) > SAMPLE_RATE*2*4 for s in self.stats.values()) or any(q.full() for q in self.queues.values()):
                self.failure = 'COMPARISON_BACKLOG_LIMIT'
                raise SpeechUnavailable('A recognizer fell over four seconds behind. The comparison stopped without dropping audio.',
                                        code='COMPARISON_BACKLOG_LIMIT')
            if self.audio_origin is None:
                self.audio_origin = monotonic()-len(audio)/(SAMPLE_RATE*2)
            self.frames += len(audio)//2
            self.last_activity = monotonic()
            self.arrival_lag_ms = round(max(0,self.last_activity-self.audio_origin-self.frames/SAMPLE_RATE)*1000)
            self.max_arrival_lag_ms = max(self.max_arrival_lag_ms,self.arrival_lag_ms)
            chunk_energy = 0
            for sample in memoryview(audio).cast('h'):
                self.energy += sample*sample
                chunk_energy += sample*sample
                self.clipped += abs(sample) >= 32760
            self.peak_chunk_rms=max(self.peak_chunk_rms,math.sqrt(chunk_energy/max(1,len(audio)//2)))
            for name in self.children:
                stat = self.stats[name]
                stat['pending'] += len(audio)
                stat['maximum'] = max(stat['maximum'],stat['pending'])
                self.queues[name].put_nowait(bytearray(audio))
        return self.poll_events()

    def poll_events(self):
        if self.failure:
            raise SpeechUnavailable('The comparison stopped: '+self.failure, code=self.failure)
        return []  # Never feed experimental or competing text to the coaching engine.

    def finish(self):
        self.finishing = True
        for queue in self.queues.values():
            queue.put(None, timeout=1)
        deadline = monotonic()+self.final_timeout
        for done in self.done.values():
            if not done.wait(max(0,deadline-monotonic())):
                self.failure = 'COMPARISON_FINAL_TIMEOUT'
                self.abort.set()
                raise SpeechUnavailable('Final transcription is taking too long.', code='COMPARISON_FINAL_TIMEOUT')
        return self.poll_events()

    def retract(self):
        return None

    def release(self):
        self.abort.set()
        for thread in self.threads.values():
            thread.join(timeout=1)
        if self.ended is None:
            self.ended, self.cpu_ended = monotonic(), process_time()
        self.last_digest = self.last_response = None

    def snapshot(self):
        with self.lock:
            providers = {}
            for name, stat in self.stats.items():
                providers[name] = dict(turns=deepcopy(list(self.rows[name].values())),status=stat['status'],
                    processed_seconds=stat['frames']/SAMPLE_RATE,
                    backlog_seconds=round(stat['pending']/(SAMPLE_RATE*2),2),
                    max_backlog_seconds=round(stat['maximum']/(SAMPLE_RATE*2),2),sha256=stat['digest'].hexdigest())
            elapsed = (self.ended or monotonic())-self.started
            cpu = (self.cpu_ended or process_time())-self.cpu_started
            return dict(providers=providers,audio_seconds=self.frames/SAMPLE_RATE,
                complete=self.frames>0 and self.released and all(s['status']=='COMPLETE' for s in self.stats.values()) and not self.failure,
                failure=self.failure,cancelled=self.abort.is_set() and any(s['status']!='COMPLETE' for s in self.stats.values()),
                identical_input=self.released and len({p['sha256'] for p in providers.values()})==1
                    and all(s['frames']==self.frames for s in self.stats.values()),
                arrival_lag_ms=self.arrival_lag_ms,max_arrival_lag_ms=self.max_arrival_lag_ms,
                peak_chunk_rms_dbfs=round(20*math.log10(max(self.peak_chunk_rms/32768,1e-6)),1),
                app_cpu_core_percent=round(cpu/max(elapsed,.001)*100,1),
                rms_dbfs=round(20*math.log10(max(math.sqrt(self.energy/max(1,self.frames))/32768,1e-6)),1),
                clipped_percent=round(self.clipped/max(1,self.frames)*100,3))

    def status(self):
        return dict(super().status(),provider='XAI_MOONSHINE_COMPARISON')
