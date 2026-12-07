"""텍스트 수직 흐름. 전체 대화는 메모리, 부모가 검토한 질문만 SQLite에 보관."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4
import json
import sqlite3

from .ede.engine import Engine
from .ede.reasoner import OfflineReasoner
from .ede.state import ConversationState

QUESTIONS = ["마인크래프트 마을에 돈이 생기면 어떤 일이 벌어질까?",
             "동물들이 도시를 설계한다면 무엇이 달라질까?",
             "모두에게 똑같이 나누는 건 언제나 공평할까?"]


def utcnow():
    return datetime.now(timezone.utc).isoformat()


class Product:
    def __init__(self, db_path, reasoner=None):
        self.db_path = str(db_path)
        self.reasoner = reasoner or OfflineReasoner()
        self.sessions = {}
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self.db() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS saved_inquiries (
                id TEXT PRIMARY KEY, parent_account_id TEXT NOT NULL,
                question_text TEXT NOT NULL, created_at TEXT NOT NULL, reviewed_at TEXT NOT NULL,
                source_session_id TEXT UNIQUE, source_turn_ids TEXT NOT NULL)""")

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def saved(self):
        with self.db() as conn:
            rows = conn.execute("SELECT * FROM saved_inquiries ORDER BY created_at DESC").fetchall()
        return [dict(r, source_turn_ids=json.loads(r["source_turn_ids"])) for r in rows]

    def bootstrap(self):
        return dict(questions=QUESTIONS, saved_inquiries=self.saved(), engine_mode=self.reasoner.mode,
                    audio_enabled=False)

    def start(self, data):
        if data.get("consent_active") is not True or data.get("child_assent") is not True:
            raise ValueError("부모의 텍스트 처리 동의와 아이의 참여 의사를 확인해 주세요.")
        topic = data.get("topic", "").strip()
        memory = []
        if data.get("saved_inquiry_id"):
            inquiry = next((q for q in self.saved() if q["id"] == data["saved_inquiry_id"]), None)
            if not inquiry:
                raise ValueError("저장한 질문을 찾을 수 없습니다.")
            topic = inquiry["question_text"]
            memory = [dict(record_kind='SAVED_INQUIRY', question_text=topic, saved_inquiry_id=inquiry["id"],
                           reviewed_at=inquiry["reviewed_at"])]
        if not topic or len(topic) > 500:
            raise ValueError("주제를 1~500자로 입력하세요.")
        sid = uuid4().hex
        state = ConversationState(sid, topic=topic, family_context=memory)
        state.controls["consent_active"] = True
        # Legacy text prototype: explicitly reopening a saved inquiry authorizes
        # this existing item. The Guided onboarding consent integration is future work.
        state.controls['context_consent_active'] = bool(memory)
        self.sessions[sid] = dict(engine=Engine(state, self.reasoner), started=monotonic(),
                                  phase="live", feedback=[])
        return self.view(sid)

    def session(self, sid):
        if sid not in self.sessions:
            raise ValueError("세션이 없거나 서버 재시작으로 종료되었습니다.")
        return self.sessions[sid]

    def now(self, sid):
        return int((monotonic() - self.session(sid)["started"]) * 1000)

    def decide(self, sid, *, manual_request=False):
        engine = self.session(sid)["engine"]
        pending = engine.prepare(self.now(sid), manual_request=manual_request)
        return engine.commit(pending, self.now(sid))

    def view(self, sid):
        session = self.session(sid)
        state = session["engine"].state
        return dict(session_id=sid, topic=state.topic, state_version=state.version,
            phase=session["phase"], controls=state.controls,
            turns=list(state.turns.values()), active_card=state.active_card,
            engine_mode=self.reasoner.mode, invalidated_count=len(state.invalidations),
            feedback=session["feedback"], last_decision=state.decisions[-1] if state.decisions else None)

    def event(self, sid, data):
        session = self.session(sid)
        if session["phase"] != "live":
            raise ValueError("종료한 세션에는 발언을 추가할 수 없습니다.")
        engine = session["engine"]
        kind = data.get("event_type", "TRANSCRIPT_FINAL")
        tid = data.get("turn_id") or uuid4().hex
        if kind in ("TRANSCRIPT_CORRECTED", "SPEAKER_REASSIGNED"):
            old = engine.state.turns.get(tid)
            if not old:
                raise ValueError("정정할 발언이 없습니다.")
            event = dict(old, event_type=kind, turn_id=tid,
                         text=data.get("text", old["text"]), speaker=data.get("speaker", old["speaker"]))
            event.pop("transcript_version", None)
        else:
            now = self.now(sid)
            event = dict(event_type=kind, turn_id=tid, text=data.get("text", ""),
                speaker=data.get("speaker", "UNKNOWN"), start_ms=now, end_ms=now, source="PARENT_ENTERED_TEXT")
        if len(event["text"]) > 4000:
            raise ValueError("발언은 4000자 이내로 입력하세요.")
        engine.push(event)
        self.decide(sid)
        return self.view(sid)

    def control(self, sid, data):
        session = self.session(sid)
        engine = session["engine"]
        command = data.get("command")
        if command == "end":
            engine.controls(paused=True)
            session["phase"] = "reflect"
        elif session["phase"] != "live":
            raise ValueError("대화가 종료되었습니다.")
        elif command == "pause":
            engine.controls(paused=True)
        elif command == "resume":
            engine.controls(paused=False)
        elif command == "revoke_consent":
            engine.controls(consent_active=False, paused=True)
            # 이미 저장을 승인한 질문과 세션 처리 동의는 별개의 선택이다.
            engine.state.turns.clear()
            engine.state.events.clear()
            engine.state.observations.clear()
            engine.state.display_history.clear()
            engine.state.decisions.clear()
            engine.state.invalidations.clear()
            session["feedback"].clear()
            session["phase"] = "reflect"
        elif command == "manual_help":
            self.decide(sid, manual_request=True)
        elif command == "child_stop":
            engine.controls(child_wants_stop=True)
            engine.controls(paused=True)
            session["phase"] = "reflect"
        else:
            raise ValueError("지원하지 않는 동작입니다.")
        return self.view(sid)

    def reflection(self, sid):
        session = self.session(sid)
        if session["phase"] != "reflect":
            raise ValueError("대화를 마친 뒤 회고할 수 있습니다.")
        state = session["engine"].state
        candidates = [dict(question_text=t["text"], source_turn_ids=[t["turn_id"]])
            for t in state.turns.values() if t["speaker"] == "CHILD" and
            t["transcript_status"] in ("FINAL", "CORRECTED") and "?" in t["text"]][-2:]
        return dict(candidates=candidates, state_version=state.version,
            note="아이의 실제 질문 후보입니다. 문구를 확인·수정한 뒤 한 개만 저장하거나 건너뛸 수 있어요.")

    def save(self, sid, data):
        self.reflection(sid)
        state = self.session(sid)["engine"].state
        if data.get("parent_reviewed") is not True:
            raise ValueError("부모 검토 후 저장할 수 있습니다.")
        if data.get("state_version") != state.version:
            raise ValueError("대화가 정정되었습니다. 회고를 다시 확인해 주세요.")
        text = data.get("question_text", "").strip()
        if not text or len(text) > 500:
            raise ValueError("질문을 1~500자로 입력하세요.")
        ids = data.get("source_turn_ids", [])
        if not isinstance(ids, list) or any(not isinstance(tid, str) or tid not in state.turns or
            state.turns[tid]["speaker"] != "CHILD" or state.turns[tid]["transcript_status"] == "PARTIAL"
            for tid in ids):
            raise ValueError("질문의 발언 근거를 확인해 주세요.")
        qid = uuid4().hex
        try:
            with self.db() as conn:
                conn.execute("INSERT INTO saved_inquiries VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (qid, "local_parent", text, utcnow(), utcnow(), sid, json.dumps(ids)))
        except sqlite3.IntegrityError:
            raise ValueError("이 세션의 질문은 이미 저장했습니다. 홈에서 수정할 수 있어요.") from None
        return dict(id=qid, question_text=text)

    def edit_saved(self, qid, data):
        text = data.get("question_text", "").strip()
        if not text or len(text) > 500 or data.get("parent_reviewed") is not True:
            raise ValueError("수정한 질문을 확인해 주세요.")
        with self.db() as conn:
            cur = conn.execute("UPDATE saved_inquiries SET question_text=?, reviewed_at=? WHERE id=?",
                               (text, utcnow(), qid))
            if not cur.rowcount:
                raise ValueError("질문을 찾을 수 없습니다.")

    def delete_saved(self, qid):
        with self.db() as conn:
            conn.execute("DELETE FROM saved_inquiries WHERE id=?", (qid,))

    def delete_session(self, sid):
        self.sessions.pop(sid, None)

    def feedback(self, sid, data):
        session = self.session(sid)
        state = session["engine"].state
        card = state.active_card
        if not card or data.get("display_id") != card["display_id"]:
            raise ValueError("현재 표시된 제안에서 선택해 주세요.")
        if data.get("action") not in ("selected", "used", "dismissed"):
            raise ValueError("지원하지 않는 피드백")
        index = data.get("option_index")
        if type(index) is not int or not 0 <= index < len(card["proposals"]):
            raise ValueError("선택지를 확인해 주세요.")
        session["feedback"].append(dict(display_id=card["display_id"], option_index=index,
                                         action=data["action"], at_ms=self.now(sid)))
        return self.view(sid)

    def delete_all(self):
        self.sessions.clear()
        with self.db() as conn:
            conn.execute("DELETE FROM saved_inquiries")
        with self.db() as conn:
            conn.execute("VACUUM")
