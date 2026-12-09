from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock

from evaluations.coaching_loop.lunch_source import (
    SOURCE, lunch_case, lunch_schedule, parse_source, tape_digest,
)
from src.guided_events import validate_event
from src.ede.reasoner import ProviderError
from evaluations.coaching_loop.lunch_replay import LunchCapture
from tests.archive_fixtures import requires_archive


class LunchProviderTests(TestCase):
    def test_provider_error_stops_next_poll_before_dispatch(self):
        provider = Mock(telemetry=[])
        provider.request.side_effect = ProviderError("PROVIDER_STREAM_ERROR")
        capture = LunchCapture(provider)
        capture.request_limit = 80
        capture.clock = lambda: 0
        capture.run = {"requests": []}
        with self.assertRaisesRegex(ProviderError, "PROVIDER_STREAM_ERROR"):
            capture.request({}, task="COACHING")
        with self.assertRaisesRegex(ProviderError, "PROVIDER_STREAM_ERROR"):
            capture.check_run()
        with self.assertRaisesRegex(ProviderError, "PROVIDER_STREAM_ERROR"):
            capture.request({}, task="DISCUSSION_SCOPE")
        self.assertEqual(provider.request.call_count, 1)
        self.assertEqual(len(capture.run["requests"]), 1)


@requires_archive(SOURCE)
class LunchReplaySourceTests(TestCase):
    def setUp(self):
        self.case = lunch_case()
        self.turns = self.case["source_turns"]
        self.schedule = lunch_schedule(self.case, "lunch-a", 150)

    def test_same_frozen_text_and_clock_in_both_arms(self):
        second = lunch_schedule(self.case, "lunch-b", 900)
        self.assertEqual(len(self.schedule), 188)
        self.assertEqual(self.case["source"]["tape_sha256"],
                         "fc3d7a56494636dfba51c1975ff94449e7173b93df0d070dbfded370ac83398d")
        for ((at, event), (at2, other), original) in zip(self.schedule, second, self.turns):
            validate_event(event, "lunch-a")
            self.assertEqual(at - 150, at2 - 900)
            self.assertEqual(at - event["end_ms"], 1000)
            self.assertEqual(event["turn_id"], other["turn_id"])
            self.assertEqual(event["event_id"], other["event_id"])
            self.assertEqual(event["text"], original["text"])
            self.assertEqual(other["text"], original["text"])
            self.assertEqual(event["event_type"], "TRANSCRIPT_FINAL")
            self.assertIsNone(event["asr_confidence"])
            self.assertFalse(event["word_timings"])

    def test_final_only_release_never_at_the_onset_of_a_long_passage(self):
        long_reading = self.turns[96]
        self.assertTrue(long_reading["text"].startswith("It says students make healthier"))
        self.assertEqual(long_reading["start_ms"], 571_000)
        self.assertEqual(long_reading["end_ms"], 618_000)
        self.assertEqual(long_reading["release_ms"], 619_000)
        ready = [e for at, e in self.schedule if at - 150 <= 610_000]
        self.assertFalse(any(e["turn_id"] == "t97" for e in ready))
        self.assertTrue(any(e["turn_id"] == "t96" for e in ready))

    def test_ties_and_unanchored_neighbours_keep_source_order_and_uncertainty(self):
        self.assertEqual([at for at, _ in self.schedule], sorted(at for at, _ in self.schedule))
        joint = [e for at, e in self.schedule if at - 150 == 641_000]
        self.assertEqual([e["turn_id"] for e in joint], ["t101", "t102", "t103"])
        self.assertEqual([e["speaker"] for e in joint], ["PARENT", "CHILD", "PARENT"])
        unknowns = [event for _, event in self.schedule if event["speaker"] == "UNKNOWN"]
        self.assertEqual(len(unknowns), 38)
        self.assertTrue(all(e["speaker_id"] is None and e["role_source"] == "UNASSIGNED"
                            for e in unknowns))
        readings = [t for t in self.turns if t["magazine_reading"]]
        self.assertEqual(len(readings), 6)
        self.assertTrue(all(t["speaker_role"] == "CHILD" for t in readings))
        self.assertTrue(all("magazine_reading" not in e for _, e in self.schedule))

    def test_source_changes_fail_and_analyst_examples_stay_out(self):
        md = SOURCE.read_text(encoding="utf-8")
        heading = "## Full conversation"
        self.assertIn(heading, md)
        inserted = md.replace(heading, "Do not send this example to the model.\n" + heading)
        self.assertEqual(tape_digest(parse_source(inserted)), tape_digest(self.turns))
        with self.assertRaisesRegex(ValueError, "fragment is missing"):
            parse_source(md.replace("So why this topic this week?", "A newly written question?"))
        changed = deepcopy(self.case)
        changed["source_turns"][0]["end_ms"] += 20
        with self.assertRaisesRegex(ValueError, "frozen source"):
            lunch_schedule(changed, "lunch", 0)

    def test_archived_review_labels_and_english_labels_replay_identical_turns(self):
        legacy = SOURCE.read_text(encoding="utf-8")
        for caption, original in [
                ("## Full conversation", "## 전체 대화"),
                ("See section time", "구간 시각 참조"),
                ("**Eden · child**", "**Eden · 아이**"),
                ("**Eden · child · reading from magazine**", "**Eden · 아이 · 잡지 낭독**"),
                ("**Noah · father**", "**Noah · 아빠**"),
                ("**Mixed / unresolved**", "**혼합·미확정**"),
                ("**Speaker unresolved**", "**화자 미확정**")]:
            self.assertIn(caption, legacy)
            legacy = legacy.replace(caption, original)
        self.assertEqual(parse_source(legacy), self.turns)
