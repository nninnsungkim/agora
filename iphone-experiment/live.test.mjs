import assert from 'node:assert/strict';
import test from 'node:test';
import { LiveAudioCapture, MAX_PENDING_BYTES } from './live.mjs';

const pcm = (frames, amplitude = 2000) => ({
  data: new Int16Array(frames).fill(amplitude).buffer, channels: 1, sampleRate: 16000,
});
const tick = () => new Promise(resolve => setImmediate(resolve));

test('200 ms trial batches send before half a second and retain ordered flush', async () => {
  const sizes=[];
  const capture=new LiveAudioCapture(async(path,body,headers)=>{
    if(path==='/stream/start')assert.equal(body.compact_response,true);
    if(path==='/stream/chunk')sizes.push(body.byteLength);
    return {stream:{next_sequence:Number(headers?.['X-Agora-Sequence']||0)+1}};
  },{sessionId:'s',speaker:'AUTO',batchBytes:6400,compactResponse:true,onResult:()=>{},onError:e=>{throw e;}});
  await capture.start();capture.push(pcm(1600),100);await tick();assert.deepEqual(sizes,[]);
  capture.push(pcm(1600),200);await tick();assert.deepEqual(sizes,[6400]);
  capture.push(pcm(400),225);await capture.finish();assert.deepEqual(sizes,[6400,800]);
});

function fixture(handler = async () => {}) {
  const calls = [], errors = [], results = [];
  const request = async (path, body, headers, options) => {
    const call = { path, body, headers, options };
    calls.push(call);
    await handler(call);
    return { stream: { next_sequence: Number(headers?.['X-Agora-Sequence'] || 0) + 1 } };
  };
  const capture = new LiveAudioCapture(request, {
    sessionId: 'session', speaker: 'CHILD', onResult: r => results.push(r), onError: e => errors.push(e),
  });
  return { capture, calls, errors, results };
}

test('streams ordered batches while open, flushes the tail, and wipes owned copies', async () => {
  const f = fixture();
  await f.capture.start();
  assert.equal(f.calls[0].body.compact_response, undefined);
  const source = pcm(3200);
  f.capture.push(source, 200);
  const owned = new Uint8Array(f.capture.queue[0]);
  await tick();
  assert.equal(f.calls.length, 1); // A short tail waits for more audio.
  f.capture.push(pcm(8000), 700);
  await tick();
  assert.equal(f.capture.state, 'open');
  assert.equal(f.calls.filter(c => c.path === '/stream/chunk').length, 1);
  f.capture.push(pcm(800), 750);
  await f.capture.finish();
  const chunks = f.calls.filter(c => c.path === '/stream/chunk');
  assert.deepEqual(chunks.map(c => c.headers['X-Agora-Sequence']), ['0', '1']);
  assert.equal(chunks.reduce((sum, c) => sum + c.body.byteLength, 0), 24000);
  assert.ok(chunks.every(c => new Uint8Array(c.body).every(b => b === 0)));
  assert.ok(owned.every(b => b === 0));
  assert.notEqual(new Int16Array(source.data)[0], 0); // Native-owned input was not mutated.
  assert.equal(f.capture.pendingBytes, 0);
  assert.equal(f.capture.state, 'closed');
  assert.equal(f.calls.at(-1).path, '/stream/finish');
  assert.deepEqual(f.errors, []);
});

test('finish waits for the outstanding request and sends remaining audio once', async () => {
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  const f = fixture(c => c.path === '/stream/chunk' && c.headers['X-Agora-Sequence'] === '0' ? wait : undefined);
  await f.capture.start();
  f.capture.push(pcm(8000), 500);
  f.capture.push(pcm(1600), 600);
  const finished = f.capture.finish();
  await tick();
  assert.equal(f.calls.filter(c => c.path === '/stream/chunk').length, 1);
  assert.equal(f.calls.some(c => c.path === '/stream/finish'), false);
  release();
  await finished;
  assert.deepEqual(f.calls.map(c => c.path), ['/stream/start', '/stream/chunk', '/stream/chunk', '/stream/finish']);
  assert.equal(f.capture.pendingBytes, 0);
});

test('cancellation aborts in-flight audio, wipes queued audio, and ignores the late result', async () => {
  const f = fixture(c => {
    if (c.path !== '/stream/chunk') return;
    return new Promise((resolve, reject) => c.options.signal.addEventListener('abort', () => reject(new Error('aborted'))));
  });
  await f.capture.start();
  f.capture.push(pcm(8000), 500);
  f.capture.push(pcm(1600), 600);
  const queued = new Uint8Array(f.capture.queue[0]);
  await f.capture.cancel();
  assert.ok(queued.every(b => b === 0));
  assert.equal(f.capture.pendingBytes, 0);
  assert.equal(f.results.length, 1);
  assert.deepEqual(f.errors, []);
  assert.equal(f.calls.at(-1).path, '/stream/cancel');
});

test('a slow connection stops capture at the pending audio cap', async () => {
  const f = fixture(c => {
    if (c.path !== '/stream/chunk') return;
    return new Promise((resolve, reject) => c.options.signal.addEventListener('abort', () => reject(new Error('aborted'))));
  });
  await f.capture.start();
  f.capture.push(pcm(MAX_PENDING_BYTES / 2), 4000);
  f.capture.push(pcm(1), 4001);
  await tick();
  assert.equal(f.capture.state, 'failed');
  assert.equal(f.errors.length, 1);
  assert.match(f.errors[0].message, /falling behind/);
  assert.equal(f.capture.pendingBytes, 0);
  assert.equal(f.capture.queue.length, 0);
});

test('a mismatched server sequence stops processing and releases audio', async () => {
  const f = fixture();
  f.capture.request = async (path, body) => ({ stream: { next_sequence: 99 } });
  await f.capture.start();
  f.capture.push(pcm(8000), 500);
  await tick();
  assert.equal(f.capture.state, 'failed');
  assert.equal(f.errors.length, 1);
  assert.match(f.errors[0].message, /sequence/);
  assert.equal(f.capture.pendingBytes, 0);
});

test('a server wall limit stops once, discards later audio, and finishes without cancellation', async () => {
  let reply, stopped, limits=0;
  const calls=[];
  const capture=new LiveAudioCapture(async (path,body,headers)=>{
    calls.push(path);
    if(path.endsWith('/chunk')){
      await new Promise(resolve=>{reply=resolve;});
      return {capture_limit_reached:true,stream:{next_sequence:1}};
    }
    return {stream:{}};
  },{sessionId:'s',speaker:'AUTO',onResult:()=>{},onError:assert.fail,onLimit:()=>{
    limits++;
    stopped=capture.finish();
  }});
  await capture.start();
  capture.push(pcm(8000),1);
  capture.push(pcm(8000),2);
  reply();
  await tick();
  await stopped;
  capture.push(pcm(100),3);
  assert.equal(limits,1);
  assert.equal(capture.state,'closed');
  assert.equal(capture.pendingBytes,0);
  assert.deepEqual(calls,['/stream/start','/stream/chunk','/stream/finish']);
});
