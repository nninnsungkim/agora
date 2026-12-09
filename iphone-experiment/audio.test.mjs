import assert from 'node:assert/strict';
import test from 'node:test';
import { addPcm, createCapture, releaseCapture, wavFromCapture } from './audio.mjs';

const pcm = (frames, amplitude) => ({
  data: new Int16Array(frames).fill(amplitude).buffer,
  channels: 1,
  sampleRate: 16000,
});

test('a pause closes a spoken turn and WAV preserves the real PCM rate and samples', () => {
  const capture = createCapture('CHILD');
  assert.equal(addPcm(capture, pcm(3200, 0), 200), false);
  assert.equal(addPcm(capture, pcm(3200, 2000), 400), false);
  assert.equal(addPcm(capture, pcm(11999, 0), 1150), false);
  assert.equal(addPcm(capture, pcm(1, 0), 1151), true);
  assert.equal(capture.lastVoiceAt, 400);

  const wav = wavFromCapture(capture);
  const header = new DataView(wav);
  assert.equal(new TextDecoder().decode(wav.slice(0, 4)), 'RIFF');
  assert.equal(header.getUint32(24, true), 16000);
  assert.equal(header.getUint16(34, true), 16);
  assert.equal(header.getUint32(40, true), wav.byteLength - 44);
  assert.equal(header.getInt16(44 + 3200 * 2, true), 2000);
});

test('silence remains unvoiced and the in-memory turn cannot exceed its duration cap', () => {
  const capture = createCapture('PARENT');
  assert.equal(addPcm(capture, pcm(16000 * 17, 0), 17000), true);
  assert.equal(capture.lastVoiceAt, null);
  assert.equal(capture.frames, 16000 * 16);
});

test('releasing a capture overwrites owned PCM copies and drops their references', () => {
  const capture = createCapture('CHILD');
  addPcm(capture, pcm(3200, 2000), 200);
  const ownedBytes = new Uint8Array(capture.chunks[0]);
  releaseCapture(capture);
  assert.ok(ownedBytes.every(byte => byte === 0));
  assert.deepEqual(capture.chunks, []);
  assert.equal(capture.frames, 0);
  assert.equal(capture.lastVoiceAt, null);
  releaseCapture(capture);
});
