export const LIVE_SAMPLE_RATE = 16000;
export const BATCH_BYTES = LIVE_SAMPLE_RATE;
export const MAX_PENDING_BYTES = LIVE_SAMPLE_RATE * 2 * 4;
export const CAPTURE_LIMIT_MS = 15 * 60_000;

export class LiveAudioCapture {
  constructor(request, { sessionId, speaker, onResult, onError, onLimit, batchBytes=BATCH_BYTES, compactResponse=false }) {
    if(!Number.isInteger(batchBytes)||batchBytes<3200||batchBytes>32000||batchBytes%2)throw new Error('Invalid audio batch size.');
    this.batchBytes=batchBytes;
    this.request = request;
    this.sessionId = sessionId;
    this.speaker = speaker;
    this.compactResponse = compactResponse;
    this.onResult = onResult;
    this.onError = onError;
    this.onLimit = onLimit;
    this.id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    this.queue = [];
    this.pendingBytes = 0;
    this.frames = 0;
    this.sequence = 0;
    this.state = 'new';
    this.worker = null;
    this.abortRequest = null;
    this.lastVoiceAt = null;
    this.limitReached = false;
  }

  async start() {
    const result = await this.request('/stream/start', {
      session_id: this.sessionId, stream_id: this.id, speaker: this.speaker,
      ...(this.compactResponse ? {compact_response:true} : {}),
    });
    if (this.state !== 'new') {
      await this.request('/stream/cancel', { session_id: this.sessionId, stream_id: this.id });
      return;
    }
    this.state = 'open';
    this.onResult(result);
  }

  push({ data, channels, sampleRate }, observedAt) {
    if (this.state !== 'open' || this.limitReached) return;
    if (channels !== 1 || sampleRate !== LIVE_SAMPLE_RATE || !data.byteLength || data.byteLength % 2) {
      this.fail(new Error('Live input needs mono 16-bit PCM at 16 kHz.'));
      return;
    }
    const remaining = LIVE_SAMPLE_RATE * CAPTURE_LIMIT_MS / 1000 - this.frames;
    const frames = Math.min(data.byteLength / 2, remaining);
    const bytes = data.slice(0, frames * 2);
    if (this.pendingBytes + bytes.byteLength > MAX_PENDING_BYTES) {
      new Uint8Array(bytes).fill(0);
      this.fail(new Error('The connection is falling behind live audio. Capture stopped. Try again on the same Wi-Fi.'));
      return;
    }
    let energy = 0;
    for (const sample of new Int16Array(bytes)) energy += sample * sample;
    if (frames && Math.sqrt(energy / frames) > 420) this.lastVoiceAt = observedAt;
    this.queue.push(bytes);
    this.pendingBytes += bytes.byteLength;
    this.frames += frames;
    this.kick();
    if (this.frames * 1000 / LIVE_SAMPLE_RATE >= CAPTURE_LIMIT_MS) this.reachLimit();
  }

  reachLimit() {
    if (this.limitReached) return;
    this.limitReached = true;
    this.onLimit?.();
  }

  kick() {
    if (!this.worker) {
      this.worker = this.drain().catch(error => {
        this.fail(error);
        throw error;
      }).finally(() => {
        this.worker = null;
        const queuedBytes = this.queue.reduce((total, bytes) => total + bytes.byteLength, 0);
        if ((this.state === 'open' && queuedBytes >= this.batchBytes) ||
            (this.state === 'finishing' && queuedBytes > 0)) this.kick();
      });
      // Capture errors are reported through onError, including when no caller awaits.
      this.worker.catch(() => {});
    }
    return this.worker;
  }

  async drain() {
    while (this.state === 'open' || this.state === 'finishing') {
      const queuedBytes = this.queue.reduce((total, bytes) => total + bytes.byteLength, 0);
      if (!queuedBytes || (this.state === 'open' && queuedBytes < this.batchBytes)) return;
      const parts = [];
      let count = 0;
      while (this.queue.length && count < LIVE_SAMPLE_RATE * 2) {
        const bytes = this.queue[0];
        const take = Math.min(bytes.byteLength, LIVE_SAMPLE_RATE * 2 - count);
        parts.push(bytes.slice(0, take));
        if (take === bytes.byteLength) this.queue.shift();
        else this.queue[0] = bytes.slice(take);
        new Uint8Array(bytes).fill(0);
        count += take;
      }
      const packet = new Uint8Array(count);
      let offset = 0;
      for (const part of parts) {
        packet.set(new Uint8Array(part), offset);
        offset += part.byteLength;
        new Uint8Array(part).fill(0);
      }
      this.abortRequest = new AbortController();
      try {
        const result = await this.request('/stream/chunk', packet.buffer, {
          'Content-Type': 'application/octet-stream', 'X-Agora-Session': this.sessionId,
          'X-Agora-Stream': this.id, 'X-Agora-Sequence': String(this.sequence),
        }, { signal: this.abortRequest.signal });
        if (this.state === 'closed' || this.state === 'failed') return;
        if (result.stream.next_sequence !== this.sequence + 1) throw new Error('The server returned an unexpected audio sequence.');
        this.sequence += 1;
        this.onResult(result);
        if (result.capture_limit_reached) {
          // The server has already drained the last accepted audio into final
          // transcript events. Never send buffered microphone data past that point.
          this.clearQueue();
          if (this.state === 'open') this.reachLimit();
          return;
        }
      } finally {
        packet.fill(0);
        this.pendingBytes -= count;
        this.abortRequest = null;
      }
    }
  }

  clearQueue() {
    for (const bytes of this.queue) new Uint8Array(bytes).fill(0);
    this.pendingBytes -= this.queue.reduce((total, bytes) => total + bytes.byteLength, 0);
    this.queue.length = 0;
  }

  fail(error) {
    if (this.state === 'closed' || this.state === 'failed') return;
    this.state = 'failed';
    this.abortRequest?.abort();
    this.clearQueue();
    this.onError(error);
    void this.request('/stream/cancel', { session_id: this.sessionId, stream_id: this.id }).catch(() => {});
  }

  async finish({pause=false} = {}) {
    if (this.state !== 'open') throw new Error('This capture is no longer active.');
    this.state = 'finishing';
    await this.kick();
    if (this.queue.length) await this.kick();
    if (this.state !== 'finishing') throw new Error('The capture stopped before finalization.');
    try {
      const result = await this.request('/stream/finish', {
        session_id: this.sessionId, stream_id: this.id, ...(pause ? {pause:true} : {}),
      });
      this.onResult(result);
      this.state = 'closed';
    } catch (error) {
      this.fail(error);
      throw error;
    } finally {
      this.clearQueue();
    }
  }

  async cancel() {
    if (this.state === 'closed') return;
    this.state = 'closed';
    this.abortRequest?.abort();
    this.clearQueue();
    if (this.worker) await this.worker.catch(() => {});
    await this.request('/stream/cancel', { session_id: this.sessionId, stream_id: this.id });
  }
}
