import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

test('microphone resampling preserves ten seconds of samples at each supported device rate',()=>{
  const source=readFileSync(new URL('./pcm-worklet.js',import.meta.url),'utf8');
  for(const rate of [16000,44100,48000]){
    const buffers=[];let Processor;
    class AudioWorkletProcessor{constructor(){this.port={postMessage:buffer=>{if(buffer!=='flushed')buffers.push(new Int16Array(buffer));}};}}
    vm.runInNewContext(source,{AudioWorkletProcessor,sampleRate:rate,registerProcessor:(_,type)=>{Processor=type;}});
    const processor=new Processor();
    for(let offset=0;offset<rate*10;offset+=128){
      const block=Float32Array.from({length:Math.min(128,rate*10-offset)},(_,i)=>.2*Math.sin(2*Math.PI*1000*(offset+i)/rate));
      processor.process([[block]]);
    }
    processor.port.onmessage({data:'flush'});
    const samples=buffers.flatMap(buffer=>[...buffer]);
    assert.ok(Math.abs(samples.length-160000)<=1,`${rate}: ${samples.length}`);
    let crossings=0;
    for(let i=1;i<samples.length;i++)if(samples[i-1]<=0&&samples[i]>0)crossings++;
    assert.ok(Math.abs(crossings-10000)<=1,`${rate}: ${crossings} cycles`);
    assert.ok(samples.every(n=>Math.abs(n)<7000));
    assert.equal(processor.samples.length,0);
  }
});
