export function requireMicrophoneOrigin(location = globalThis.location, secure = globalThis.isSecureContext) {
  const host = location?.hostname || '';
  const loopback = host === 'localhost' || host.endsWith('.localhost') ||
    host === '[::1]' || /^127(?:\.\d{1,3}){3}$/.test(host);
  if (!secure || (location.protocol !== 'https:' && !(location.protocol === 'http:' && loopback))) {
    throw Error('Open Agora with its HTTPS link to use the microphone. On this computer, localhost also works.');
  }
}

export class ConversationWakeLock {
  constructor(onUnavailable, page = document, wakeLock = navigator.wakeLock) {
    this.page = page;
    this.wakeLock = wakeLock;
    this.onUnavailable = onUnavailable;
    this.active = false;
    this.revision = 0;
    this.syncVisibility = () => { void this.sync(); };
  }

  setActive(active) {
    if (active === this.active) return;
    this.active = active;
    if (active) this.page.addEventListener('visibilitychange', this.syncVisibility);
    else this.page.removeEventListener('visibilitychange', this.syncVisibility);
    this.syncVisibility();
  }

  async sync() {
    const revision = ++this.revision;
    if (!this.active || this.page.visibilityState !== 'visible') {
      this.onUnavailable(false);
      const old = this.sentinel;
      this.sentinel = null;
      if (old && !old.released) await old.release().catch(() => {});
      return;
    }
    if (this.sentinel && !this.sentinel.released) return;
    if (!this.wakeLock) {
      this.onUnavailable(true);
      return;
    }
    try {
      const lock = await this.wakeLock.request('screen');
      if (revision !== this.revision) {
        await lock.release();
        return;
      }
      this.sentinel = lock;
      this.onUnavailable(false);
      lock.addEventListener('release', () => {
        if (this.sentinel !== lock) return;
        this.sentinel = null;
        this.onUnavailable(this.active && this.page.visibilityState === 'visible');
      }, {once: true});
    } catch {
      // A power policy may refuse the lock. Recording can continue.
      if (revision === this.revision) this.onUnavailable(true);
    }
  }
}

export class BrowserMicrophone {
  constructor(onBuffer,onEnded,{deviceId='',onLevel=null,noiseSuppression=false}={}){this.onBuffer=onBuffer;this.onEnded=onEnded;this.context=null;this.media=null;this.deviceId=deviceId;this.onLevel=onLevel;this.noiseSuppression=noiseSuppression;this.diagnostics={frames:0,first_buffer_at:null,last_buffer_at:null,max_buffer_gap_ms:0,peak_chunk_rms_dbfs:-120};}
  async start(){
    requireMicrophoneOrigin();
    this.media=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:false,noiseSuppression:this.noiseSuppression,...(this.deviceId?{deviceId:{exact:this.deviceId}}:{})}});
    this.diagnostics.requested_noise_suppression=this.noiseSuppression;
    if(this.onEnded)this.media.getAudioTracks().forEach(track=>track.addEventListener('ended',this.onEnded,{once:true}));
    try{
      this.context=new AudioContext();await this.context.audioWorklet.addModule('/pcm-worklet.js');
      const settings=this.media.getAudioTracks()[0].getSettings();
      this.diagnostics.context_sample_rate=this.context.sampleRate;
      this.diagnostics.track_settings=Object.fromEntries(['sampleRate','channelCount','echoCancellation','noiseSuppression','autoGainControl'].filter(k=>settings[k]!==undefined).map(k=>[k,settings[k]]));
      this.source=this.context.createMediaStreamSource(this.media);this.node=new AudioWorkletNode(this.context,'agora-pcm');
      this.node.port.onmessage=event=>{
        if(event.data==='flushed'){this.flushed?.();return;}
        const now=performance.now(),stats=this.diagnostics;
        stats.first_buffer_at??=now;
        if(stats.last_buffer_at!==null)stats.max_buffer_gap_ms=Math.max(stats.max_buffer_gap_ms,now-stats.last_buffer_at);
        stats.last_buffer_at=now;
        const pcm=new Int16Array(event.data);let energy=0;
        for(const value of pcm)energy+=value*value;
        stats.frames+=pcm.length;
        stats.audio_seconds=stats.frames/16000;
        stats.delivery_elapsed_seconds=(now-stats.first_buffer_at)/1000;
        const db=20*Math.log10(Math.max(Math.sqrt(energy/Math.max(1,pcm.length))/32768,1e-6));
        stats.peak_chunk_rms_dbfs=Math.max(stats.peak_chunk_rms_dbfs,db);
        this.onLevel?.(db);
        this.onBuffer({data:event.data,channels:1,sampleRate:16000});
      };
      this.mute=this.context.createGain();this.mute.gain.value=0;this.source.connect(this.node).connect(this.mute).connect(this.context.destination);await this.context.resume();
    }catch(error){await this.stop();throw error;}
  }
  async stop(){
    if(this.node&&this.context?.state==='running')await new Promise(resolve=>{const timer=setTimeout(resolve,500);this.flushed=()=>{clearTimeout(timer);resolve();};this.node.port.postMessage('flush');});
    this.node?.port.close();this.source?.disconnect();this.node?.disconnect();
    this.media?.getTracks().forEach(track=>{if(this.onEnded)track.removeEventListener('ended',this.onEnded);track.stop();});
    if(this.context&&this.context.state!=='closed')await this.context.close();this.media=null;this.context=null;
  }
}

export function voiceWav(chunks,frames){
 const buffer=new ArrayBuffer(44+frames*2),view=new DataView(buffer),bytes=new Uint8Array(buffer);
 function str(offset,value){for(let i=0;i<value.length;i++)bytes[offset+i]=value.charCodeAt(i);}
 str(0,'RIFF');view.setUint32(4,36+frames*2,true);str(8,'WAVEfmt ');view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);view.setUint32(24,16000,true);view.setUint32(28,32000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);str(36,'data');view.setUint32(40,frames*2,true);
 let at=44;for(const chunk of chunks){bytes.set(new Uint8Array(chunk),at);at+=chunk.byteLength;new Uint8Array(chunk).fill(0);}return buffer;
}
