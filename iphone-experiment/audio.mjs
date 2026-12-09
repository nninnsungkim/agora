export const END_PAUSE_MS = 750;
export const TURN_LIMIT_MS = 16_000;

export function createCapture(role) {
  return { role, chunks: [], frames: 0, sampleRate: 0, lastVoiceFrame: null, lastVoiceAt: null };
}

export function addPcm(capture, buffer, observedAt) {
  const { data, channels, sampleRate } = buffer;
  if (channels !== 1 || !Number.isInteger(sampleRate) || sampleRate < 8000 || sampleRate > 48000
      || data.byteLength % 2 || (capture.sampleRate && capture.sampleRate !== sampleRate)) {
    throw new Error('The microphone format changed. Try recording this turn again.');
  }
  capture.sampleRate = sampleRate;
  const remaining = Math.round(sampleRate * TURN_LIMIT_MS / 1000) - capture.frames;
  const frames = Math.min(data.byteLength / 2, remaining);
  if (frames > 0) {
    const bytes = data.slice(0, frames * 2);
    const samples = new Int16Array(bytes);
    let energy = 0;
    for (const sample of samples) energy += sample * sample;
    capture.chunks.push(bytes);
    capture.frames += frames;
    if (Math.sqrt(energy / frames) > 420) {
      capture.lastVoiceFrame = capture.frames;
      capture.lastVoiceAt = observedAt;
    }
  }
  const trailingSilence = capture.lastVoiceFrame !== null &&
    (capture.frames - capture.lastVoiceFrame) * 1000 / sampleRate >= END_PAUSE_MS;
  return trailingSilence || capture.frames * 1000 / sampleRate >= TURN_LIMIT_MS;
}

export function wavFromCapture(capture) {
  const byteCount = capture.frames * 2;
  const file = new ArrayBuffer(44 + byteCount);
  const view = new DataView(file);
  const bytes = new Uint8Array(file);
  const putText = (offset, text) => {
    for (let index = 0; index < text.length; index++) bytes[offset + index] = text.charCodeAt(index);
  };
  putText(0, 'RIFF');
  view.setUint32(4, 36 + byteCount, true);
  putText(8, 'WAVEfmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, capture.sampleRate, true);
  view.setUint32(28, capture.sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  putText(36, 'data');
  view.setUint32(40, byteCount, true);
  let offset = 44;
  for (const chunk of capture.chunks) {
    bytes.set(new Uint8Array(chunk), offset);
    offset += chunk.byteLength;
  }
  return file;
}

export function releaseCapture(capture) {
  if (!capture) return;
  for (const chunk of capture.chunks) new Uint8Array(chunk).fill(0);
  capture.chunks.length = 0;
  capture.frames = 0;
  capture.lastVoiceFrame = null;
  capture.lastVoiceAt = null;
}
