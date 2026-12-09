"""Real xAI + real browser/app transport, using a licensed virtual audio source.

No physical microphone, private recording, fake provider response, or coaching call.
"""
import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import secrets
import sys
from threading import Thread
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from evaluations.speech_pilot.endpoint_pipeline import REPORT, WORK, Budget, sha
from evaluations.speech_pilot.prepare import wav_bytes, pcm_bytes
from evaluations.speech_pilot.run import secret, receipt_matches, save, metrics
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.xai_live import XAILiveSpeech
from src.xai_speech import replay_stream_events


class Tap:
    """Observe actual socket traffic; never alter a packet or retention response."""
    def __init__(self, socket):
        self.socket = socket
        self.pcm = bytearray()
        self.events = []; self.chunks = []; self.epoch = perf_counter()

    def __getattr__(self, name):
        return getattr(self.socket, name)

    def send(self, message):
        if isinstance(message, bytes):
            if len(self.pcm)+len(message) > 32000*65:
                raise ValueError('Public diagnostic audio limit')
            self.pcm.extend(message)
            self.chunks.append(dict(received_ms=(perf_counter()-self.epoch)*1000,
                size=len(message), sha256=sha(message)))
        return self.socket.send(message)

    def recv(self, *args, **kwargs):
        raw = self.socket.recv(*args, **kwargs)
        event = json.loads(raw)
        if event.get('type') == 'transcript.created':
            self.epoch = perf_counter()
        self.events.append(dict(received_ms=(perf_counter()-self.epoch)*1000,
            audio_sent_ms=len(self.pcm)/32, event=event))
        return raw


INIT = r"""
window.pilot = {http:[], renders:[], ended:false};
const originalFetch = window.fetch.bind(window);
window.fetch = async (url, options) => {
  const path = new URL(url, location.href).pathname;
  const started = performance.now();
  let copy = null;
  if(path === '/stream/chunk') copy = new Uint8Array(options.body).slice();
  const response = await originalFetch(url, options);
  if(copy) {
    const digest = await crypto.subtle.digest('SHA-256', copy);
    window.pilot.http.push({start_ms:started, response_ms:performance.now(), size:copy.length,
      sha256:Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('')});
    copy.fill(0);
  }
  return response;
};
navigator.mediaDevices.getUserMedia = async () => {
  const context = new AudioContext({sampleRate:48000});
  const bytes = await (await originalFetch('/pilot-input.wav')).arrayBuffer();
  const buffer = await context.decodeAudioData(bytes);
  const destination = context.createMediaStreamDestination();
  // Provide the track contract, but inject a source node in the app's own clock.
  // Cross-context MediaStream loopback can underrun and is not a real microphone.
  window.pilot.media=destination.stream;
  window.pilot.buffer=buffer;
  window.pilot.source_rate = context.sampleRate;
  window.pilot.source_duration = buffer.duration;
  window.pilot.cleanup = async () => {window.pilot.source?.disconnect();buffer.getChannelData(0).fill(0);await context.close();};
  return destination.stream;
};
const originalMediaSource=AudioContext.prototype.createMediaStreamSource;
AudioContext.prototype.createMediaStreamSource=function(stream) {
  if(stream !== window.pilot.media)return originalMediaSource.call(this,stream);
  const source=this.createBufferSource();source.buffer=window.pilot.buffer;
  window.pilot.source=source;
  window.pilot.clockContext=this;
  window.pilot.worklet_context_rate=this.sampleRate;
  window.pilot.play=()=>{window.pilot.play_ms=performance.now();source.start(this.currentTime+.2);};
  source.onended=()=>{window.pilot.ended=true;window.pilot.end_ms=performance.now();};
  return source;
};
document.addEventListener('DOMContentLoaded', () => {
  new MutationObserver(() => {
    const node = document.getElementById('turns');
    if(node && node.innerText !== window.pilot.last_text) {
      window.pilot.last_text=node.innerText;
      window.pilot.renders.push({at_ms:performance.now(),text:node.innerText});
    }
  }).observe(document.body,{childList:true,subtree:true,characterData:true});
});
"""


def signal_metrics(source, received):
    import numpy as np
    from scipy.signal import correlate, correlation_lags
    x = np.frombuffer(source,dtype='<i2').astype(float)
    y = np.frombuffer(received,dtype='<i2').astype(float)
    size = min(len(x), 16000*8)
    corr = correlate(y[:size+16000*6], x[:size], method='fft')
    lags = correlation_lags(min(len(y),size+16000*6),size)
    offset = int(lags[np.argmax(corr)])
    if offset < 0:
        raise ValueError('Source start was lost; inspect controlled capture')
    n = min(len(x), len(y)-offset)
    target=y[offset:offset+n]; ref=x[:n]
    gain=float(np.dot(ref,target)/max(1,np.dot(ref,ref)))
    residual=target-ref*gain
    snr=float(10*np.log10(max(1,np.dot(target,target))/max(1,np.dot(residual,residual))))
    windows=[]
    for at in range(0,max(1,len(x)-48000),80000):
        a=x[at:at+48000]; begin=max(0,at-16000); b=y[begin:min(len(y),at+80000)]
        if len(a)<16000 or len(b)<len(a):continue
        lag=int(correlation_lags(len(b),len(a))[np.argmax(correlate(b,a,method='fft'))])
        delta=lag+begin-at
        if at+delta<0 or at+delta+len(a)>len(y):continue
        windows.append(dict(source_ms=at/16, offset_samples=delta,
            correlation=float(np.corrcoef(a,y[at+delta:at+delta+len(a)])[0,1])))
    return dict(source_offset_samples=offset, source_offset_ms=offset/16,
        source_samples=len(x), received_samples=len(y), compared_samples=n,
        gain=gain, aligned_correlation=float(np.corrcoef(ref,target)[0,1]),
        gain_adjusted_snr_db=snr, peak_abs=int(np.max(np.abs(y))),
        alignment_windows=windows,
        controlled_input_intact=n==len(x) and bool(windows) and all(
            abs(w['offset_samples']-offset)<=1 and w['correlation']>=.98 for w in windows),
        caution='Includes virtual-source 16k-to-48k conversion and the actual app resampler; not physical microphone quality')


def run():
    from playwright.sync_api import expect, sync_playwright
    from websockets.sync.client import connect
    key = secret('XAI_API_KEY')
    if not receipt_matches(key):
        raise ValueError('Current key lacks the founder adult-rehearsal retention receipt')
    fixture=json.loads((REPORT/'manifest.json').read_text())['fixtures'][1]
    audio=(WORK/(fixture['id']+'.wav')).read_bytes()
    assert sha(audio)==fixture['wav_sha256']
    budget=Budget()
    run_name='xai-app-'+str(1+sum(r['name'].startswith('xai-app') for r in budget.rows))
    attempt=budget.reserve(run_name,fixture['duration']+5)
    taps=[]
    def connector(*args,**kwargs):
        tap=Tap(connect(*args,**kwargs));taps.append(tap);return tap
    speech=XAILiveSpeech(allow_paid_api=True,key=key,connector=connector,
        audio_enabled=True,console_zdr_confirmed=True)
    token=secrets.token_hex(16)  # Existing app fragment contract requires 32 hex characters.
    result=dict(status='FAILED', actual_model_call=False, source_device='CONTROLLED_VIRTUAL_SOURCE_REAL_PUBLIC_ADULT_AUDIO')
    try:
        with closing(Repository('sqlite:///:memory:',initialize=True)) as repo:
            app=FamilyService(repo,'public-pipeline-diagnostic',transcribe=speech,recording_test=True)
            with create_server('127.0.0.1',0,token,app.rehearsal) as server:
                thread=Thread(target=server.serve_forever,kwargs={'poll_interval':.025},daemon=True);thread.start()
                try:
                    with sync_playwright() as playwright:
                        browser=playwright.chromium.launch(channel='msedge',headless=True,
                            args=['--autoplay-policy=no-user-gesture-required'])
                        page=browser.new_page();errors=[]
                        page.on('pageerror',lambda error: errors.append(str(error)))
                        page.route('**/pilot-input.wav',lambda route: route.fulfill(body=audio,content_type='audio/wav'))
                        page.add_init_script(INIT)
                        page.goto(f'http://127.0.0.1:{server.server_port}/library#local-key={token}')
                        expect(page.get_by_role('heading',name='Start a live conversation')).to_be_visible()
                        page.get_by_label('Everyone taking part is an adult and agrees to send audio to xAI for live transcription.').check()
                        page.get_by_role('button',name='Start recording',exact=True).click()
                        expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=30000)
                        before=perf_counter()*1000
                        browser_clock=page.evaluate('performance.now()')
                        after=perf_counter()*1000
                        result['clock_alignment']=dict(browser_ms=browser_clock,
                            host_ms=(before+after)/2, uncertainty_ms=(after-before)/2)
                        page.evaluate('window.pilot.play()')
                        print('Actual app is streaming the licensed adult recording.',flush=True)
                        # App CSP forbids eval; Playwright's wait helper uses eval internally.
                        # Poll in the driver instead of weakening the actual app policy.
                        deadline=perf_counter()+fixture['duration']+10
                        next_probe=perf_counter()
                        result['source_clock_checks']=[]
                        while not page.evaluate('window.pilot.ended'):
                            if perf_counter()>=next_probe:
                                probe=page.evaluate('({clock:pilot.clockContext.currentTime,state:pilot.clockContext.state,packets:pilot.http.length,indicator:document.getElementById("recording-indicator").textContent,error:document.getElementById("error").textContent})')
                                result['source_clock_checks'].append(probe)
                                print(json.dumps(dict(source_clock=probe)),flush=True)
                                next_probe=perf_counter()+10
                            if perf_counter()>deadline:raise TimeoutError('Controlled source did not finish')
                            page.wait_for_timeout(100)
                        # Wait for the controlled source tail to travel through the worklet.
                        page.wait_for_timeout(350)
                        page.get_by_role('button',name='Stop recording',exact=True).click()
                        expect(page.locator('#recording-indicator')).to_have_text('Stopped',timeout=25000)
                        page.wait_for_timeout(400)
                        observation=page.evaluate('({http:pilot.http,renders:pilot.renders,play_ms:pilot.play_ms,end_ms:pilot.end_ms,source_rate:pilot.source_rate,worklet_context_rate:pilot.worklet_context_rate,source_duration:pilot.source_duration,final_text:document.getElementById("turns").innerText})')
                        result.update(browser=observation,browser_errors=errors,
                            turns=deepcopy(list(app.rehearsal.engine.state.turns.values())),
                            closed_stream=deepcopy(app.rehearsal.closed_stream))
                        page.screenshot(path=str(REPORT/(run_name+'-final.png')),full_page=True)
                        page.evaluate('window.pilot.cleanup()');browser.close()
                    result['status']='COMPLETE'
                finally:
                    server.shutdown();thread.join(timeout=3);app.close()
    except Exception as error:
        import traceback
        result.update(error_type=type(error).__name__,error_code=getattr(error,'code',None),
            diagnostic=str(error).replace(key,'[redacted]').replace(token,'[redacted]')[:3000],
            stack=[dict(file=Path(t.filename).name,line=t.lineno,function=t.name) for t in traceback.extract_tb(error.__traceback__)])
        print('APP FAILURE '+type(error).__name__,flush=True)
    finally:
        for i,tap in enumerate(taps):
            with (REPORT/f'{run_name}-socket-{i}-events.jsonl').open('w',encoding='utf-8') as log:
                for event in tap.events:log.write(json.dumps(event)+'\n')
            if tap.pcm:
                result['actual_model_call']=True
                captured=bytes(tap.pcm)
                (WORK/(run_name+'-captured.wav')).write_bytes(wav_bytes(captured))
                signal=signal_metrics(pcm_bytes(audio),captured);save(REPORT/(run_name+'-signal.json'),signal)
                result.update(pcm_sha256=sha(captured),provider_chunks=tap.chunks,signal=signal,
                    provider_epoch_host_ms=tap.epoch*1000)
                try:
                    native=replay_stream_events(tap.events,len(captured)/32000);native.pop('events',None)
                    adjusted=deepcopy(fixture)
                    for word in adjusted['reference_words']:
                        word['start_ms']+=signal['source_offset_ms'];word['end_ms']+=signal['source_offset_ms']
                    result.update(result=native,metrics=metrics(adjusted,native,tap.events,'xai'))
                except Exception as error:
                    result['replay_error_type']=type(error).__name__
                tap.pcm[:]=bytes(len(tap.pcm));tap.pcm.clear()
        save(REPORT/(run_name+'.json'),result);attempt['status']=result['status'];budget.write()
    print(json.dumps(dict(status=result['status'],signal=result.get('signal'),metrics=result.get('metrics',{}).get('comparable_text_errors'))),flush=True)
    if result['status']!='COMPLETE':raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api',action='store_true',required=True)
    parser.parse_args();run()
