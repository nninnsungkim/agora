class AgoraPCM extends AudioWorkletProcessor {
  constructor(){super();this.phase=0;this.sum=0;this.count=0;this.samples=[];this.port.onmessage=e=>{if(e.data==='flush'){if(this.count)this.samples.push(Math.max(-32768,Math.min(32767,Math.round(this.sum/this.count*32767))));this.emit();this.sum=0;this.count=0;this.port.postMessage('flushed');}};}
  emit(){if(!this.samples.length)return;const buffer=new Int16Array(this.samples).buffer;this.samples.fill(0);this.samples=[];this.port.postMessage(buffer,[buffer]);}
  process(inputs){
    const mono=inputs[0]?.[0];if(!mono)return true;
    const ratio=sampleRate/16000;
    for(const value of mono){this.sum+=value;this.count++;this.phase++;
      if(this.phase>=ratio){this.samples.push(Math.max(-32768,Math.min(32767,Math.round(this.sum/this.count*32767))));this.phase-=ratio;this.sum=0;this.count=0;}
    }
    if(this.samples.length>=1600)this.emit();return true;
  }
}
registerProcessor('agora-pcm',AgoraPCM);
