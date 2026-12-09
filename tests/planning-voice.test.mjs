import test from 'node:test';
import assert from 'node:assert/strict';
import { planningTurns, createPlanningVoice } from '../companion-web/src/planning-voice.js';

const committed = id => ({ type: 'input_audio_buffer.committed', item_id: id });
const transcript = (id, text) => ({ type: 'conversation.item.input_audio_transcription.completed', item_id: id, transcript: text });
const output = (id, text) => ({ type: 'response.output_audio_transcript.done', response_id: id, item_id: 'msg_' + id, transcript: text });
const done = (id, items = []) => ({ type: 'response.done', response: { id, status: 'completed', output: items } });
const played = id => ({ type: 'output_audio_buffer.stopped', response_id: id });
const action = id => ({ type: 'function_call', name: 'request_plan', call_id: id, status: 'completed' });

test('planning keeps original parent order and saves assistant speech only after playback', async () => {
  const saved = [];
  const t = planningTurns({ onTurn: turn => saved.push(turn), onError: assert.fail });
  t.receive(committed('1')); t.receive(output('a', 'What would you keep?'));
  t.receive(done('a')); t.receive(played('a')); t.receive(committed('2'));
  t.receive(transcript('2', 'The ending.')); await t.drain();
  assert.equal(saved.length, 0);
  t.receive(transcript('1', 'Shorter, please.')); await t.drain();
  assert.deepEqual(saved.map(({ role, text }) => [role, text]), [
    ['parent', 'Shorter, please.'], ['assistant', 'What would you keep?'], ['parent', 'The ending.'],
  ]);
  t.receive(transcript('1', 'Shorter, please.')); await t.drain();
  assert.equal(saved.length, 3);
});

test('an interrupted answer never enters the draft, even after its late done event', async () => {
  const saved = [];
  const t = planningTurns({ onTurn: turn => saved.push(turn), onError: assert.fail });
  t.receive(output('a', 'Add a planet activity and a poster.'));
  t.receive(done('a')); await t.drain();
  assert.equal(saved.length, 0);
  t.cut('a'); t.receive(played('a'));
  t.receive(transcript('2', 'No poster, just talk.')); await t.drain();
  assert.deepEqual(saved.map(x => x.text), ['No poster, just talk.']);
});

test('an explicit plan tool waits for parent text, cannot double write, and can drain its own queue', async () => {
  const saved = [];
  const t = planningTurns({ onTurn: async ({ text }) => {
      saved.push(text); return {plan_request_allowed:text !== '좋네'};
    },
    onPlanRequest: async () => { await t.drain(); saved.push('PLAN'); }, onError: assert.fail });
  t.receive(transcript('0', '좋네')); t.receive(done('r0', [action('f0')])); await t.drain();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(saved, ['좋네']);
  t.receive(committed('1')); t.receive(done('r1', [action('f1')]));
  t.receive(done('r1', [action('f1')])); t.receive(done('r2', [action('f2')]));
  await t.drain(); assert.deepEqual(saved, ['좋네']);
  t.receive(transcript('1', '그걸로 십 분짜리 계획 짜 줘.'));
  await t.drain(); await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(saved, ['좋네', '그걸로 십 분짜리 계획 짜 줘.', 'PLAN']);
});

test('a failed or unsaved parent transcription blocks later planning intent', async () => {
  for (const upstreamFailure of [false, true]) {
    const errors = [];
    const t = planningTurns({ onTurn: () => { throw Error('version conflict'); },
      onPlanRequest: assert.fail, onError: r => errors.push(r) });
    t.receive(committed('1'));
    t.receive(upstreamFailure ? { type: 'conversation.item.input_audio_transcription.failed', item_id: '1' }
      : transcript('1', 'Different ending.'));
    t.receive(done('r1', [action('f1')])); await t.drain();
    assert.deepEqual(errors, ['turn_unsaved']);
  }
});

test('a delayed writer request from before a parent correction cannot finalize the revised draft', async () => {
  const t = planningTurns({ onTurn: () => ({plan_request_allowed:true}), onPlanRequest: assert.fail, onError: assert.fail });
  t.receive(committed('1')); t.receive(transcript('1', 'Make this plan.'));
  t.receive({ type:'response.created', response:{id:'r1'} });
  t.receive({ type:'input_audio_buffer.speech_started' });
  t.receive(committed('2')); t.receive(transcript('2', 'Wait, leave that out.'));
  t.receive(done('r1', [action('f1')]));
  await t.drain();
  await new Promise(resolve => setImmediate(resolve));
});

test('permission refusal stays local; delayed permission after switching to text releases the mic', async t => {
  const originalRtc = Object.getOwnPropertyDescriptor(globalThis, 'RTCPeerConnection');
  const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true });
  Object.defineProperty(globalThis, 'RTCPeerConnection', { value: class {}, configurable: true });
  t.after(() => {
    if (originalRtc) Object.defineProperty(globalThis, 'RTCPeerConnection', originalRtc);
    else delete globalThis.RTCPeerConnection;
    if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator);
    else delete globalThis.navigator;
  });
  let grant, stopped = 0;
  const denied = Object.assign(new Error(), { name: 'NotAllowedError' });
  let getUserMedia = () => Promise.reject(denied);
  Object.defineProperty(globalThis.navigator, 'mediaDevices', {
    value: { getUserMedia: opts => getUserMedia(opts) }, configurable: true });
  const states = [];
  const voice = createPlanningVoice({ connect: assert.fail, disconnect: assert.fail, onState: s => states.push(s) });
  await voice.start(); assert.equal(states.at(-1).reason, 'permission');
  getUserMedia = () => new Promise(resolve => { grant = resolve; });
  const permission = voice.start(); await voice.stop();
  grant({ getTracks: () => [{ stop: () => stopped++ }] });
  await permission; assert.equal(stopped, 1);
});
