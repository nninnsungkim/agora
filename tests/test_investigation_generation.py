import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest

from evaluations.speech_pilot.investigation_generation import InvestigationGeneration, WiringProvider
from src.ede.reasoner import ProviderError


def context():
    return {"state_version": 7, "session_evidence": [
        {"turn_id": "source-a", "text": "An example.", "transcription_evidence": {"eligible": True}},
    ]}


class GatedProvider(WiringProvider):
    def __init__(self, folder):
        super().__init__()
        self.folder = Path(folder)
        self.second = Event()
        self.release = Event()

    def request(self, packet, *, output_schema, **kwargs):
        lane = list(output_schema["properties"])[0]
        recorded = [json.loads(line) for line in (self.folder / "requests.jsonl").read_text().splitlines()]
        assert any(r["kind"] == "reservation" and r["lanes"] == [lane] for r in recorded)
        if lane == "counterexample":
            self.second.set()
            if not self.release.wait(3):
                raise AssertionError("Expected both requests to be in flight")
        else:
            self.second.wait(3)
        result = super().request(packet, output_schema=output_schema, **kwargs)
        self.telemetry.append({"usage": {"input_tokens": 40}, "lane": lane})
        return result


class PairedGenerationTests(unittest.TestCase):
    def test_release_each_lane_independently_with_its_own_usage(self):
        with TemporaryDirectory() as folder:
            provider = GatedProvider(folder)
            adapter = InvestigationGeneration(provider, folder, max_calls=2)
            try:
                source = context()
                adapter.dispatch("parallel", 20, source)
                source["session_evidence"].clear()
                self.assertTrue(provider.second.wait(3))
                ready = []
                until = monotonic() + 3
                while not ready and monotonic() < until:
                    ready = adapter.drain()
                    if not ready:
                        sleep(0.005)
                self.assertEqual([r["lane"] for r in ready], ["question"])
                self.assertEqual(ready[0]["card"]["evidence_turn_ids"], ["source-a"])
                with self.assertRaises(ProviderError):
                    adapter.dispatch("parallel", 40, context())
            finally:
                provider.release.set()
                adapter.close()
            self.assertEqual([r["lane"] for r in adapter.drain()], ["counterexample"])
            records = [json.loads(line) for line in (Path(folder) / "requests.jsonl").read_text().splitlines()]
            self.assertEqual({r["telemetry"]["lane"]: r["lanes"] for r in records if r["kind"] == "completion"},
                             {"question": ["question"], "counterexample": ["counterexample"]})
            self.assertEqual(len({r["input_sha256"] for r in records}), 1)

    def test_combined_request_same_prompt_context_and_contract_as_parallel(self):
        class Capture(WiringProvider):
            def __init__(self):
                super().__init__()
                self.requests = []

            def request(self, packet, **options):
                self.requests.append((packet, options))
                return super().request(packet, **options)

        providers = {}
        with TemporaryDirectory() as folder:
            for arm, limit in (("single", 1), ("parallel", 2)):
                provider = providers[arm] = Capture()
                adapter = InvestigationGeneration(provider, Path(folder) / arm, max_calls=limit)
                adapter.dispatch(arm, 20, context())
                adapter.close()
                rows = adapter.drain()
                self.assertEqual(len(rows), 2)
                self.assertTrue(all(r["card"] and r["plan"] and r["safeguards"] for r in rows))
        packet, combined = providers["single"].requests[0]
        parallel = providers["parallel"].requests
        self.assertEqual(len(parallel), 2)
        for independent_packet, opts in parallel:
            self.assertEqual(independent_packet, packet)
            lane = next(iter(opts["output_schema"]["properties"]))
            self.assertEqual(opts["output_schema"]["properties"][lane], combined["output_schema"]["properties"][lane])
            self.assertEqual(opts["prompt"], combined["prompt"])
        self.assertEqual(sum(o["max_output_tokens"] for _, o in parallel), combined["max_output_tokens"])

    def test_bad_sibling_card_is_an_error_and_leaves_valid_lane_intact(self):
        class Broken(WiringProvider):
            def request(self, *args, **kwargs):
                result = super().request(*args, **kwargs)
                del result["question"]["safeguards"]
                return result

        with TemporaryDirectory() as folder:
            adapter = InvestigationGeneration(Broken(), folder, max_calls=1)
            adapter.dispatch("single", 20, context())
            adapter.close()
            left, right = adapter.drain()
            self.assertTrue(left["error"])
            self.assertIsNone(left["card"])
            self.assertTrue(right["card"])
            self.assertIsNone(right["error"])
            with self.assertRaises(FileExistsError):
                InvestigationGeneration(Broken(), folder, max_calls=1)

    def test_wait_does_not_become_a_display_candidate(self):
        with TemporaryDirectory() as folder:
            adapter = InvestigationGeneration(WiringProvider(), folder, max_calls=1)
            adapter.dispatch("single", 20, {"session_evidence": [], "state_version": 0})
            adapter.close()
            self.assertEqual([(r["card"], r["error"]) for r in adapter.drain()], [(None, None)] * 2)
