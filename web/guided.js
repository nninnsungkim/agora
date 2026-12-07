"use strict";

const $ = id => document.getElementById(id);
let sessionId = null;
let connectionKey = "";
let busy = false;
let inputKind = null;
let renderedState = "";
const renderAcks = new Set();

async function post(path, input) {
  const sentAt = performance.now();
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Agora-Key": connectionKey},
      body: JSON.stringify(input),
      signal: controller.signal,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Request failed.");
    result.clientRequestStartedAt = sentAt;
    return result;
  } finally {
    clearTimeout(timeout);
  }
}

async function run(action, clearError = true) {
  if (busy) return;
  busy = true;
  if (clearError) $("error").hidden = true;
  document.querySelectorAll("button").forEach(button => { button.disabled = true; });
  try {
    await action();
  } catch (error) {
    $("error").textContent = error.message;
    $("error").hidden = false;
  } finally {
    busy = false;
    document.querySelectorAll("button").forEach(button => { button.disabled = false; });
  }
}

function newTurn() {
  const random = crypto.getRandomValues(new Uint32Array(4));
  $("turn-id").value = Array.from(random).join("-");
  $("revision").value = 1;
  $("event-type").value = "TRANSCRIPT_PARTIAL";
  $("text").value = "";
}

function confirmPreview(data, renderState) {
  const card = previewCard(data);
  if (!card || renderAcks.has(card.display_id) || document.hidden) return;
  const activeSession = data.session_id;
  renderAcks.add(card.display_id);
  requestAnimationFrame(() => requestAnimationFrame(async () => {
    if (document.hidden || sessionId !== activeSession || renderedState !== renderState) {
      renderAcks.delete(card.display_id); return;
    }
    try { await post('/guidance/rendered', {session_id:activeSession,display_id:card.display_id,client_kind:'BROWSER'}); }
    catch { renderAcks.delete(card.display_id); }
  }));
}

function previewCard(data) {
  const card = data.presentation?.card;
  if (card?.delivery_status === 'ISSUED' && Number.isFinite(data.clientRequestStartedAt) &&
      performance.now() - data.clientRequestStartedAt > card.delivery_deadline_ms - data.server_now_ms) return null;
  return card;
}

function render(data) {
  const latestAudio = data.audio_operations[data.audio_operations.length - 1];
  const renderState = JSON.stringify([data.session_id, data.state_version, latestAudio,
    data.presentation, data.last_decision]);
  if (renderState === renderedState) {
    confirmPreview(data, renderState);
    return;
  }
  renderedState = renderState;
  sessionId = data.session_id;
  inputKind = data.input_kind;
  $("session").hidden = false;
  $("event-form").hidden = inputKind !== "SYNTHETIC_TEXT";
  $("status").textContent = `${sessionId} · ${inputKind} · state v${data.state_version} · ${data.stt_mode} · ${data.coach_mode}`;
  const card = previewCard(data);
  $("coach-preview").textContent = card?.guidance?.message || (card?.proposals || []).map(p =>
    [p.parent_instruction,p.suggested_question].filter(Boolean).join(' ')).join('\n') || 'Following the conversation';
  confirmPreview(data, renderState);
  $("turns").replaceChildren();
  for (const turn of data.turns) {
    const item = document.createElement("div");
    item.className = "turn";
    const text = document.createElement("p");
    text.textContent = `${turn.turn_id} · revision ${turn.transcript_version} · ${turn.transcript_status}\n${turn.speaker} / ${turn.speaker_id || "no detected speaker ID"} / ${turn.role_source}\n${turn.start_ms}–${turn.end_ms} ms (${turn.timing_source}) · ASR ${turn.asr_confidence ?? "unmeasured"}\n${turn.text}`;
    item.append(text);
    if (inputKind === "SYNTHETIC_TEXT") {
      const edit = document.createElement("button");
      edit.className = "secondary";
      edit.textContent = "Update turn";
      edit.addEventListener("click", () => {
        $("turn-id").value = turn.turn_id;
        $("revision").value = turn.transcript_version + 1;
        $("event-type").value = turn.transcript_status === "PARTIAL" ? "TRANSCRIPT_FINAL" : "TRANSCRIPT_CORRECTED";
        $("text").value = turn.text;
        $("role").value = turn.speaker;
        $("speaker-id").value = turn.speaker_id || "";
        $("confidence").value = turn.asr_confidence ?? 0.95;
        $("start-ms").value = turn.start_ms;
        $("end-ms").value = turn.end_ms;
      });
      item.append(edit);
    }
    $("turns").append(item);
  }
  $("context").textContent = JSON.stringify(data.context, null, 2);
  $("decision").textContent = JSON.stringify(data.last_decision, null, 2);
  $("history").textContent = JSON.stringify({events: data.events, invalidations: data.invalidations}, null, 2);
  $("audio").textContent = JSON.stringify({operations: data.audio_operations, retention: data.retention}, null, 2);
}

$("connect").addEventListener("submit", event => {
  event.preventDefault();
  run(async () => {
    connectionKey = $("key").value;
    const result = await post("/start", {adult_script_consent: $("consent").checked,
      input_kind: "SYNTHETIC_TEXT", topic: $("topic").value});
    render(result.diagnostics);
    newTurn();
  });
});
$("inspect").addEventListener("click", () => run(async () => {
  connectionKey = $("key").value;
  render(await post("/diagnostics", {}));
}));
$("new-turn").addEventListener("click", newTurn);
$("refresh").addEventListener("click", () => run(async () => render(await post("/diagnostics", {session_id: sessionId}))));
$("event-form").addEventListener("submit", event => {
  event.preventDefault();
  run(async () => {
    let roleSource = $("role").value === "UNKNOWN" ? "UNASSIGNED" : "MANUAL_INPUT";
    if (["TRANSCRIPT_CORRECTED", "SPEAKER_REASSIGNED"].includes($("event-type").value)) {
      roleSource = "PARENT_CORRECTION";
    }
    const result = await post("/events", {
      schema_version: "guided.turn.v1", session_id: sessionId,
      event_id: Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"),
      event_type: $("event-type").value, turn_id: $("turn-id").value,
      transcript_version: Number($("revision").value), text: $("text").value,
      speaker: $("role").value, speaker_id: $("speaker-id").value || null,
      role_source: roleSource,
      source: "SYNTHETIC_TEXT", input_kind: "SYNTHETIC_TEXT", timing_source: "SYNTHETIC",
      start_ms: Number($("start-ms").value), end_ms: Number($("end-ms").value),
      asr_confidence: Number($("confidence").value), speaker_confidence: null,
      overlap_ms: null, word_timings: [],
    });
    render(result.diagnostics);
    $("revision").value = Number($("revision").value) + 1;
  });
});
$("end").addEventListener("click", () => run(async () => {
  await post("/control", {session_id: sessionId, action: "end"});
  sessionId = null;
  inputKind = null;
  renderedState = "";
  renderAcks.clear();
  $("session").hidden = true;
  for (const id of ["turns", "context", "decision", "history", "audio", "status", "coach-preview"]) $(id).replaceChildren();
  newTurn();
}));
setInterval(() => {
  if (sessionId && !busy && !document.hidden) {
    run(async () => render(await post("/diagnostics", {session_id: sessionId})), false);
  }
}, 1000);
