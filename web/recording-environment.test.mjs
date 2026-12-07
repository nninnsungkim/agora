import test from 'node:test';
import assert from 'node:assert/strict';
import {ConversationWakeLock, requireMicrophoneOrigin} from './library-audio.js';

const settle = () => new Promise(resolve => setImmediate(resolve));

class Page extends EventTarget {
  visibilityState = 'visible';
  show(state) {
    this.visibilityState = state;
    this.dispatchEvent(new Event('visibilitychange'));
  }
}

class Sentinel extends EventTarget {
  released = false;
  async release() {
    this.released = true;
    this.dispatchEvent(new Event('release'));
  }
}

test('recording accepts HTTPS and secure HTTP loopback, before microphone or service access', () => {
  for (const url of ['https://agora.example', 'http://localhost:8772', 'http://qa.localhost',
    'http://127.0.0.1:8766', 'http://[::1]']) {
    assert.doesNotThrow(() => requireMicrophoneOrigin(new URL(url), true));
  }
  for (const [url, secure] of [['http://agora.example', false], ['http://192.168.1.2', true],
    ['https://agora.example', false], ['http://127.0.0.1.example.org', true],
    ['file:///C:/Downloads/index.html', true]]) {
    assert.throws(() => requireMicrophoneOrigin(new URL(url), secure), /HTTPS link/);
  }
});

test('visible recording holds one screen lock, releases while hidden and reacquires on return', async () => {
  const page = new Page(), locks = [], notifications = [];
  const controller = new ConversationWakeLock(value => notifications.push(value), page, {
    async request(type) {
      assert.equal(type, 'screen');
      const lock = new Sentinel();
      locks.push(lock);
      return lock;
    }
  });
  controller.setActive(true);
  await settle();
  controller.setActive(true);
  assert.equal(locks.length, 1);
  page.show('hidden');
  assert.equal(locks[0].released, true);
  page.show('visible');
  await settle();
  assert.equal(locks.length, 2);
  controller.setActive(false);
  assert.equal(locks[1].released, true);
  page.show('hidden'); page.show('visible');
  assert.equal(locks.length, 2);
  assert.equal(notifications.includes(true), false);
});

test('a late lock for an ended recording is released without affecting a new lock', async () => {
  const page = new Page(), pending = [], notices = [];
  const controller = new ConversationWakeLock(value => notices.push(value), page, {
    request: () => new Promise(resolve => pending.push(resolve))
  });
  controller.setActive(true);
  controller.setActive(false);
  controller.setActive(true);
  const stale = new Sentinel(), current = new Sentinel();
  pending[1](current); pending[0](stale);
  await settle();
  assert.equal(stale.released, true);
  assert.equal(current.released, false);
  assert.equal(notices.at(-1), false);
});

test('a power-policy refusal is reported once and retried on return; system release is observable', async () => {
  const page = new Page(), notices = [];
  const lock = new Sentinel();
  let attempts = 0;
  const controller = new ConversationWakeLock(value => notices.push(value), page, {
    async request() {
      if (++attempts === 1) throw Error('denied');
      return lock;
    }
  });
  controller.setActive(true);
  await settle();
  controller.setActive(true);
  assert.deepEqual(notices, [true]);
  page.show('hidden');
  assert.equal(notices.at(-1), false);
  page.show('visible');
  await settle();
  assert.equal(attempts, 2);
  await lock.release();
  assert.equal(notices.at(-1), true);
  controller.setActive(false);
  assert.equal(notices.at(-1), false);
});
