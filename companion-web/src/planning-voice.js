// WebRTC for a parent's planning draft. It has no family recording controls.
export function planningTurns({ onTurn, onPlanRequest, onError }) {
  const queue = [], byId = new Map(), responses = new Map();
  let writing = Promise.resolve(), failed = false, lastParent = null, requestedParent = null;
  let latestInput = null, speaking = false;
  function entry(id, role) {
    if (!id) return null;
    if (!byId.has(id)) {
      const row = { id, role, ready: false };
      byId.set(id, row);
      queue.push(row);
    }
    return byId.get(id);
  }
  function response(id) {
    if (!responses.has(id)) responses.set(id, {
      messages: [], stopped: false, done: false, cut: false, forParent: latestInput,
    });
    return responses.get(id);
  }
  function settleAudio(r) {
    for (const row of r.messages) {
      if (r.cut) {
        row.skip = row.ready = true;
      } else if (r.done && r.stopped && row.text) {
        row.ready = true;
      }
    }
  }
  function flush() {
    while (queue[0]?.ready) {
      const row = queue.shift();
      if (row.skip) continue;
      writing = writing.then(async () => {
        if (failed) return;
        if (row.role === 'plan') {
          // The UI closes the mic and drains completed turns before writing a plan.
          // Do not await that operation from within the queue it has to drain.
          if (lastParent && lastParent === row.forParent && lastParent === latestInput &&
              !speaking && lastParent !== requestedParent) {
            requestedParent = lastParent;
            queueMicrotask(() => Promise.resolve().then(() => onPlanRequest?.()).catch(() => onError('connection')));
          }
        } else {
          const saved = await onTurn({ role: row.role, text: row.text, item_id: row.id });
          if (row.role === 'parent') lastParent = saved?.plan_request_allowed === true ? row.id : null;
        }
      }).catch(() => { failed = true; onError('turn_unsaved'); });
    }
  }
  function cut(id) {
    if (!id) return;
    const r = response(id);
    r.cut = true;
    settleAudio(r);
    flush();
  }
  function receive(e) {
    if (failed) return;
    const item = e.item || {};
    switch (e.type) {
      case 'input_audio_buffer.speech_started': speaking = true; break;
      case 'input_audio_buffer.committed':
        latestInput = e.item_id; speaking = false;
        entry(e.item_id, 'parent');
        break;
      case 'conversation.item.added':
        if (item.role === 'user') entry(item.id, 'parent');
        break;
      case 'conversation.item.input_audio_transcription.completed': {
        if (!latestInput) latestInput = e.item_id;
        const row = entry(e.item_id, 'parent');
        if (!row || row.ready) break;
        row.text = e.transcript?.trim();
        row.ready = true;
        if (!row.text) row.skip = true;
        break;
      }
      case 'conversation.item.input_audio_transcription.failed':
        failed = true; onError('turn_unsaved'); break;
      case 'response.created':
        response(e.response.id);
        break;
      case 'response.output_item.added':
        if (item.role === 'assistant' && item.type === 'message') {
          const row = entry(item.id, 'assistant'), r = response(e.response_id);
          if (row && !r.messages.includes(row)) r.messages.push(row);
          settleAudio(r);
        }
        break;
      case 'response.output_audio_transcript.done': {
        const row = entry(e.item_id, 'assistant'), r = response(e.response_id);
        if (!row) break;
        if (!r.messages.includes(row)) r.messages.push(row);
        row.text = e.transcript?.trim();
        settleAudio(r);
        break;
      }
      case 'output_audio_buffer.stopped': {
        const r = response(e.response_id);
        r.stopped = true; settleAudio(r); break;
      }
      case 'output_audio_buffer.cleared':
        cut(e.response_id); break;
      case 'response.done': {
        const r = response(e.response.id);
        r.done = true;
        if (e.response.status !== 'completed') cut(e.response.id);
        settleAudio(r);
        for (const item of e.response.output || []) {
          if (!r.cut && item.type === 'function_call' && item.name === 'request_plan' &&
              item.status === 'completed') {
            const row = entry(item.call_id, 'plan');
            if (row) { row.ready = true; row.forParent = r.forParent; }
          }
        }
        break;
      }
    }
    flush();
  }
  return { receive, cut, drain: () => writing, pending: () => queue.some(row => row.role === 'parent' || row.role === 'plan') };
}

export function createPlanningVoice({ connect, disconnect, onTurn, onPlanRequest, onState }) {
  let session = null;
  const emit = (status, reason) => onState?.({ status, reason });
  async function end(s, reason, error = false) {
    if (session !== s) return;
    session = null;
    clearTimeout(s.idle);
    clearTimeout(s.deadline);
    globalThis.removeEventListener?.('pagehide', s.leave);
    s.stream?.getTracks().forEach(track => track.stop());
    s.dc?.close(); s.pc?.close();
    if (s.audio) { s.audio.pause(); s.audio.srcObject = null; }
    const closing = s.callId ? Promise.resolve().then(() => disconnect({ call_id: s.callId })).catch(() => {}) : null;
    const unsaved = s.turns.pending() || s.parentSpeaking;
    emit((error || unsaved) ? 'error' : 'closed', unsaved ? 'turn_unsaved' : reason);
    await s.turns.drain();
    await closing;
  }
  function state(s) {
    if (session === s) emit(s.muted ? 'muted' : (s.playing ? 'speaking' : 'listening'));
  }
  function armIdle(s) {
    clearTimeout(s.idle);
    s.idle = setTimeout(() => { void end(s, 'idle'); }, 60_000);
  }
  function send(s, event) {
    if (s.dc?.readyState === 'open') s.dc.send(JSON.stringify(event));
  }
  async function start() {
    if (session) return;
    const s = { muted: false, playing: null, generating: null, parentSpeaking: false, callId: null };
    session = s;
    s.turns = planningTurns({ onTurn, onPlanRequest: () => session === s && onPlanRequest?.(),
      onError: reason => { void end(s, reason, true); } });
    s.leave = () => { void end(s); };
    globalThis.addEventListener?.('pagehide', s.leave);
    emit('connecting');
    let stage = 'unavailable';
    try {
      if (!globalThis.RTCPeerConnection || !globalThis.navigator?.mediaDevices?.getUserMedia) throw new Error();
      const mic = await navigator.mediaDevices.getUserMedia({ audio: {
        echoCancellation: true, noiseSuppression: true, autoGainControl: true,
      }, video: false });
      if (session !== s) { mic.getTracks().forEach(track => track.stop()); return; }
      s.stream = mic;
      stage = 'connection';
      s.pc = new RTCPeerConnection();
      s.audio = document.createElement('audio');
      s.audio.autoplay = true;
      s.pc.ontrack = e => {
        if (session !== s) return;
        s.audio.srcObject = e.streams[0] || new MediaStream([e.track]);
        s.audio.play().catch(() => { void end(s, 'speaker', true); });
      };
      s.pc.addTrack(mic.getAudioTracks()[0], mic);
      s.pc.onconnectionstatechange = () => {
        if (session === s && ['disconnected', 'failed', 'closed'].includes(s.pc.connectionState))
          void end(s, 'connection', true);
      };
      s.dc = s.pc.createDataChannel('oai-events');
      s.dc.onclose = () => { if (session === s) void end(s, 'connection', true); };
      s.dc.onopen = () => {
        if (session !== s) return;
        armIdle(s); state(s);
        // The first voice reply picks up the current draft; the final writer is a separate action.
        send(s, { type: 'response.create', response: { tool_choice: 'none' } });
      };
      s.dc.onmessage = ({ data }) => {
        if (session !== s) return;
        let e;
        try { e = JSON.parse(data); } catch { void end(s, 'connection', true); return; }
        switch (e.type) {
          case 'input_audio_buffer.speech_started':
            s.turns.cut(s.playing || s.generating);
            s.playing = null; s.parentSpeaking = true; clearTimeout(s.idle); state(s); break;
          case 'input_audio_buffer.speech_stopped': armIdle(s); break;
          case 'input_audio_buffer.committed': s.parentSpeaking = false; break;
          case 'response.created': s.generating = e.response.id; break;
          case 'response.done': if (s.generating === e.response.id) s.generating = null; break;
          case 'output_audio_buffer.started': s.playing = e.response_id; armIdle(s); state(s); break;
          case 'output_audio_buffer.stopped': case 'output_audio_buffer.cleared':
            if (s.playing === e.response_id) s.playing = null;
            armIdle(s); state(s); break;
          case 'error':
            if (e.error?.code !== 'response_cancel_not_active') void end(s, 'connection', true);
            return;
        }
        s.turns.receive(e);
      };
      const offer = await s.pc.createOffer();
      await s.pc.setLocalDescription(offer);
      if (session !== s) return;
      const answer = await connect({ sdp: offer.sdp });
      if (session !== s) { await disconnect({ call_id: answer.call_id }); return; }
      s.callId = answer.call_id;
      s.deadline = setTimeout(() => { void end(s, 'limit'); }, answer.max_seconds * 1000);
      await s.pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp });
    } catch (err) {
      if (session === s) await end(s, err?.name === 'NotAllowedError' ? 'permission' : stage, true);
    }
  }
  return {
    start,
    stop: () => session ? end(session) : Promise.resolve(),
    setMuted(muted) {
      if (!session?.stream) return;
      session.muted = Boolean(muted);
      session.stream.getAudioTracks().forEach(track => { track.enabled = !session.muted; });
      if (session.muted) armIdle(session);
      state(session);
    },
    interrupt() {
      if (!session) return;
      const s = session;
      s.turns.cut(s.playing || s.generating);
      if (s.generating) send(s, { type: 'response.cancel', response_id: s.generating });
      if (s.playing) send(s, { type: 'output_audio_buffer.clear' });
      s.playing = null; state(s);
    },
  };
}
