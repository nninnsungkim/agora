from pathlib import Path
from contextlib import contextmanager
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json
import unittest
from uuid import uuid4

from src.product import Product
from src.server import create_server


class ProductTests(unittest.TestCase):
    def setUp(self):
        database = test_db()
        self.path = database.__enter__()
        self.addCleanup(database.__exit__, None, None, None)
        self.product = Product(self.path)

    def start(self):
        return self.product.start(dict(topic="돈이란 무엇일까?", consent_active=True, child_assent=True))["session_id"]

    def test_complete_loop_persistence_approval_edit_continue_delete(self):
        sid = self.start()
        self.product.event(sid, dict(speaker="CHILD", text="화폐는 왜 가치가 있을까?"))
        self.product.control(sid, {"command": "end"})
        reflection = self.product.reflection(sid)
        question = reflection["candidates"][0]
        saved = self.product.save(sid, dict(question, parent_reviewed=True,
                                             state_version=reflection["state_version"]))
        self.product.delete_session(sid)
        restarted = Product(self.path)
        self.assertEqual(len(restarted.saved()), 1)
        next_session = restarted.start(dict(saved_inquiry_id=saved["id"], consent_active=True, child_assent=True))
        state = restarted.session(next_session["session_id"])["engine"].state
        self.assertEqual(state.topic, question["question_text"])
        self.assertEqual(state.family_context[0]['record_kind'], 'SAVED_INQUIRY')
        self.assertTrue(state.controls['context_consent_active'])
        restarted.edit_saved(saved["id"], dict(question_text="화폐의 가치는 어떻게 바뀔까?", parent_reviewed=True))
        self.assertIn("어떻게", restarted.saved()[0]["question_text"])
        restarted.delete_saved(saved["id"])
        self.assertEqual(restarted.saved(), [])

    def test_consent_and_child_assent_are_required(self):
        for consent, assent in ((False, True), (True, False), ("true", True)):
            with self.assertRaises(ValueError):
                self.product.start(dict(topic="질문", consent_active=consent, child_assent=assent))

    def test_correction_replaces_reflection_candidate_unknown_excluded(self):
        sid = self.start()
        data = self.product.event(sid, dict(speaker="CHILD", text="우주선이 날았어?"))
        tid = data["turns"][0]["turn_id"]
        self.product.event(sid, dict(event_type="TRANSCRIPT_CORRECTED", turn_id=tid, text="우주선이 날았다면?"))
        self.product.event(sid, dict(speaker="UNKNOWN", text="불분명한 질문?"))
        self.product.control(sid, {"command": "end"})
        candidates = self.product.reflection(sid)["candidates"]
        self.assertEqual([c["question_text"] for c in candidates], ["우주선이 날았다면?"])

    def test_pause_resume_stop_skip_no_persistence_of_transcript(self):
        sid = self.start()
        self.product.event(sid, dict(speaker="PARENT", text="저장되지 않는 개인적인 말"))
        self.product.control(sid, {"command": "pause"})
        with self.assertRaises(ValueError):
            self.product.event(sid, dict(speaker="CHILD", text="일시정지 중"))
        self.product.control(sid, {"command": "resume"})
        result = self.product.control(sid, {"command": "child_stop"})
        self.assertEqual(result["phase"], "reflect")
        self.product.delete_session(sid)
        self.assertEqual(self.product.saved(), [])
        self.assertNotIn("저장되지 않는".encode(), self.path.read_bytes())

    def test_review_and_version_and_one_question_required(self):
        sid = self.start()
        self.product.control(sid, {"command": "end"})
        version = self.product.reflection(sid)["state_version"]
        with self.assertRaises(ValueError):
            self.product.save(sid, dict(question_text="다음 질문?", parent_reviewed=False, state_version=version))
        with self.assertRaises(ValueError):
            self.product.save(sid, dict(question_text="다음 질문?", parent_reviewed=True, state_version=version - 1))
        self.product.save(sid, dict(question_text="다음 질문?", parent_reviewed=True, state_version=version))
        with self.assertRaises(ValueError):
            self.product.save(sid, dict(question_text="두 번째?", parent_reviewed=True, state_version=version))
        self.product.delete_all()
        self.assertEqual(self.product.saved(), [])
        self.assertEqual(self.product.sessions, {})

    def test_selected_is_not_recorded_as_used(self):
        sid = self.start()
        self.product.control(sid, {"command": "manual_help"})
        # 근거가 없는 시작 직후에는 제안을 만들지 않는다.
        self.product.event(sid, dict(speaker="CHILD", text="힌트 좀 줘."))
        card = self.product.view(sid)["active_card"]
        self.product.feedback(sid, dict(display_id=card["display_id"], option_index=0, action="selected"))
        self.assertEqual([f["action"] for f in self.product.view(sid)["feedback"]], ["selected"])


class HttpTests(unittest.TestCase):
    def test_real_http_route_csrf_and_full_flow(self):
        with test_db() as db_path:
            server = create_server(0, db_path)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            def call(path, data=None, method="GET", token=True):
                headers = {"Content-Type": "application/json"}
                if token: headers["X-Agora-Token"] = server.csrf_token
                req = Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                              headers=headers, method=method)
                with urlopen(req) as response:
                    return response.read()
            try:
                page = call("/")
                self.assertIn(b"<title>Agora", page)
                self.assertIn(b'/agora-icon.svg', page)
                self.assertNotIn(b'id="reflect"', page)
                with self.assertRaises(HTTPError) as denied:
                    call("/api/sessions", {}, "POST", token=False)
                self.assertEqual(denied.exception.code, 403)
                denied.exception.close()
                sid = json.loads(call("/api/sessions", dict(topic="주제", consent_active=True, child_assent=True), "POST"))["session_id"]
                call(f"/api/sessions/{sid}/events", dict(speaker="CHILD", text="왜일까?"), "POST")
                call(f"/api/sessions/{sid}/controls", dict(command="end"), "POST")
                ref = json.loads(call(f"/api/sessions/{sid}/reflection"))
                saved = json.loads(call(f"/api/sessions/{sid}/reflection", dict(ref["candidates"][0],
                    parent_reviewed=True, state_version=ref["state_version"]), "POST"))
                bootstrap = json.loads(call("/api/bootstrap"))
                self.assertEqual(bootstrap["saved_inquiries"][0]["id"], saved["id"])
                call("/api/data", {}, "DELETE")
            finally:
                server.shutdown(); server.server_close(); thread.join()


@contextmanager
def test_db():
    path = Path(__file__).resolve().parents[1] / ".local"
    path.mkdir(exist_ok=True)
    db_path = path / f"test-{uuid4().hex}.sqlite3"
    try:
        yield db_path
    finally:
        db_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
