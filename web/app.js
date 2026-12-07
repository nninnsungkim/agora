"use strict";
const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="agora-token"]').content;
let current = null, continueId = null, editAction = null;
let busy = false;
const roles = {CHILD: "아이", PARENT: "부모", UNKNOWN: "불명"};
function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function button(text, fn, cls = "text-button") {
  const b = el("button", text, cls); b.type = "button";
  b.addEventListener("click", () => perform(fn)); return b;
}
async function api(path, body, method = "POST") {
  const options = {method, headers: {"X-Agora-Token": token, "Content-Type": "application/json"}};
  if (method !== "GET") options.body = JSON.stringify(body || {});
  const r = await fetch(path, options), value = await r.json();
  if (!r.ok) throw new Error(value.error || "요청을 처리하지 못했습니다.");
  return value;
}
async function perform(fn) {
  if (busy) return;
  busy = true; $("error").hidden = true;
  document.querySelectorAll("button").forEach(b => b.disabled = true);
  try { await fn(); } catch (e) { $("error").textContent = e.message; $("error").hidden = false; }
  finally { busy = false; document.querySelectorAll("button").forEach(b => b.disabled = false); syncDisabled(); }
}
function view(name) {
  const changed = $(name).hidden;
  for (const id of ["home", "live"]) $(id).hidden = id !== name;
  $("editor").hidden = true;
  if (changed) {
    const title = $(name).querySelector("h1");
    title.tabIndex = -1; title.focus();
  }
}
function syncDisabled() {
  const paused = current && current.controls.paused;
  for (const id of ["send-turn", "utterance", "speaker", "manual"]) $(id).disabled = !!paused;
}
async function home() {
  const data = await api("/api/bootstrap", null, "GET");
  $("mode").textContent = data.engine_mode === "OFFLINE_HEURISTIC"
    ? "텍스트 체험 · 규칙 기반 코칭 · 음성 미연결" : "텍스트 체험 · 실제 LLM 코칭 · 음성 미연결";
  $("questions").replaceChildren();
  data.questions.forEach((q, i) => {
    const b = button("", async () => {
      $("topic").value = q; continueId = null; $("continuing").hidden = true;
      document.querySelectorAll(".question-card").forEach(n => n.classList.remove("selected"));
      b.classList.add("selected");
    }, "question-card");
    b.append(el("span", `0${i + 1}  /  오늘의 질문`, "number"), el("span", q));
    $("questions").append(b);
  });
  $("saved").replaceChildren();
  if (!data.saved_inquiries.length) $("saved").append(el("p", "함께 나눈 질문이 이곳에 남습니다.", "hint"));
  for (const q of data.saved_inquiries) {
    const row = el("div", undefined, "saved-item"), actions = el("div", undefined, "saved-actions");
    row.append(el("p", q.question_text));
    actions.append(button("이어가기 ↗", async () => {
      continueId = q.id; $("topic").value = q.question_text; $("continuing").hidden = false;
      $("topic").focus();
    }, "secondary"), button("수정", async () => {
      openEditor("저장한 질문 수정", q.question_text, null, async text => {
        await api(`/api/saved-inquiries/${q.id}`, {question_text: text, parent_reviewed: true}, "PATCH");
        await home();
      });
    }), button("삭제", async () => { await api(`/api/saved-inquiries/${q.id}`, {}, "DELETE"); await home(); }));
    row.append(actions); $("saved").append(row);
  }
  current = null; continueId = null; sessionStorage.removeItem("agora-session");
  $("topic").value = ""; $("continuing").hidden = true;
  $("consent").checked = false; $("assent").checked = false; view("home");
}
function renderSession(data) {
  current = data; sessionStorage.setItem("agora-session", data.session_id);
  $("live-topic").textContent = data.topic;
  $("live-status").textContent = data.controls.paused ? "잠시 쉬는 중" : "대화 중 · 텍스트 입력";
  $("pause").textContent = data.controls.paused ? "이어서 대화하기" : "잠시 멈추기";
  $("coaching").replaceChildren();
  const card = data.active_card;
  if (card) {
    const options = el("div", undefined, "options");
    card.proposals.forEach((p, i) => {
      const node = el("div", undefined, "option"); node.append(el("p", p.parent_instruction));
      if (p.suggested_question) node.append(el("blockquote", p.suggested_question));
      for (const [action, label] of [["selected", "이 접근 선택"], ["used", "실제로 사용했어요"], ["dismissed", "지금은 넘길게요"]]) {
        node.append(button(label, async () => {
          await api(`/api/sessions/${data.session_id}/feedback`, {display_id: card.display_id, option_index: i, action});
          $("feedback-status").textContent = action === "used" ? "실제로 사용했다고 기록했어요." : "선택을 기록했어요. 실제 사용 여부는 따로 기록합니다.";
        }));
      }
      options.append(node);
    });
    $("coaching").append(options);
  } else {
    let text = "지금은 아이의 이야기를 더 들어보세요.";
    if (data.controls.paused) text = "잠시 쉬어가세요. 코칭도 기다립니다.";
    else if (data.last_decision?.decision === "DEFER") text = "아직 뜻이 분명하지 않아, 조금 더 기다릴게요.";
    else if (data.last_decision?.decision === "SAFETY_HANDOFF") text = "일반 코칭을 멈추고, 보호자가 먼저 안전을 확인해 주세요.";
    else if (data.last_decision?.error) text = "코칭을 불러오지 못했어요. 대화는 그대로 이어가셔도 됩니다.";
    $("coaching").append(el("p", text, "wait"));
  }
  $("turns").replaceChildren();
  for (const t of data.turns) {
    const row = el("div", undefined, "turn");
    row.append(el("span", roles[t.speaker] || "불명", "role"), el("p", t.text), button("정정", async () => {
      openEditor("발언 · 화자 정정", t.text, t.speaker, async (text, speaker) => {
        renderSession(await api(`/api/sessions/${data.session_id}/events`, {event_type: "TRANSCRIPT_CORRECTED", turn_id: t.turn_id, text, speaker}));
        $("editor").hidden = true;
      });
    }));
    $("turns").append(row);
  }
  syncDisabled();
}
function openEditor(title, text, speaker, action) {
  $("editor-title").textContent = title; $("editor-text").value = text;
  $("editor-speaker").hidden = speaker === null; $("editor-speaker-label").hidden = speaker === null;
  if (speaker) $("editor-speaker").value = speaker;
  editAction = action; $("editor").hidden = false; $("editor-text").focus();
}
async function control(command) {
  const data = await api(`/api/sessions/${current.session_id}/controls`, {command});
  renderSession(data);
  if (data.phase !== "live") {
    await api(`/api/sessions/${current.session_id}`, {}, "DELETE");
    await home();
  }
}
$("topic").addEventListener("input", () => { continueId = null; $("continuing").hidden = true; });
$("start-form").addEventListener("submit", e => { e.preventDefault(); perform(async () => {
  const data = await api("/api/sessions", {topic: $("topic").value, saved_inquiry_id: continueId,
    consent_active: $("consent").checked, child_assent: $("assent").checked});
  renderSession(data); view("live");
}); });
$("turn-form").addEventListener("submit", e => { e.preventDefault(); perform(async () => {
  renderSession(await api(`/api/sessions/${current.session_id}/events`, {speaker: $("speaker").value, text: $("utterance").value}));
  $("utterance").value = "";
}); });
for (const [id, cmd] of [["end", "end"], ["manual", "manual_help"], ["child-stop", "child_stop"]]) $(id).addEventListener("click", () => perform(() => control(cmd)));
$("pause").addEventListener("click", () => perform(() => control(current.controls.paused ? "resume" : "pause")));
$("editor-form").addEventListener("submit", e => { e.preventDefault(); perform(async () => { await editAction($("editor-text").value, $("editor-speaker").value); $("editor").hidden = true; }); });
$("editor-cancel").addEventListener("click", () => { $("editor").hidden = true; });
$("delete-all").addEventListener("click", () => perform(async () => { await api("/api/data", {}, "DELETE"); await home(); }));
$("export").addEventListener("click", () => perform(async () => {
  const data = await api("/api/export", null, "GET"), url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
  const a = el("a"); a.href = url; a.download = "Little_Agora_질문.json"; a.click(); URL.revokeObjectURL(url);
}));
perform(async () => {
  const sid = sessionStorage.getItem("agora-session");
  await home();
  if (sid) {
    try {
      renderSession(await api(`/api/sessions/${sid}`, null, "GET"));
      if (current.phase === "live") view("live");
      else {
        await api(`/api/sessions/${sid}`, {}, "DELETE");
        await home();
      }
    }
    catch { await home(); }
  }
});
