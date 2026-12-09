"""Run one explicitly authorised preparation per fictional topic, then score held-back turns locally."""

import argparse
import json
import os
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from src.ede.prepared_cards import active_investigations, choose_investigation
from src.ede.reasoner import OpenAIReasoner
from src.session_preparation import SessionPreparation
from tests.test_prepared_transfer import CASES, snapshot


def write(path, content, *, new=False):
    with path.open("x" if new else "w", encoding="utf-8") as stream:
        json.dump(content, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())


def run(folder):
    folder.mkdir(parents=True, exist_ok=True)
    # Refuse re-entry. A crash after reservation must never silently retry.
    fixture = json.dumps(CASES, ensure_ascii=False, separators=(",", ":")).encode()
    write(
        folder / "run.json",
        dict(
            limit=5,
            model="gpt-6.1-terra",
            effort="medium",
            retries=0,
            fixture_sha256=sha256(fixture).hexdigest(),
        ),
        new=True,
    )
    write(folder / "probes.json", CASES, new=True)
    provider = OpenAIReasoner(allow_paid_api=True, max_calls=5, model="gpt-6.1-terra", stream=True)
    actual = provider.request

    def reserve(packet, **kwargs):
        assert kwargs["task"] == "PRESESSION_PREPARATION" and packet["family_context"] == []
        write(
            folder / (name + "-request.json"),
            dict(session_brief=packet["session_brief"], dispatch_reserved=True),
            new=True,
        )
        output = actual(packet, **kwargs)
        write(folder / (name + "-raw.json"), output, new=True)
        return output

    provider.request = reserve
    worker = SessionPreparation(provider, max_attempts=5)
    try:
        for name, opening, _, _, seen, novel, negatives in CASES:
            language = "ko" if name == "ink" else "en"
            token = worker.start(dict(opening=opening, language=language))
            worker._records[token]["future"].result(timeout=150)
            status = worker.status(token)
            material = worker.result(token) or []
            options = active_investigations(dict(prepared_investigations=material), language)
            decisions = []
            for category, turns in [("opportunity", seen + novel), ("distractor", negatives)]:
                for text in turns:
                    snap = snapshot(opening, text)
                    start = perf_counter()
                    choice = choose_investigation(snap, options)
                    decisions.append(
                        dict(
                            category=category,
                            text=text,
                            id=choice["id"] if choice else None,
                            card=choice["move"] if choice else None,
                            matching_us=round((perf_counter() - start) * 1e6, 1),
                        )
                    )
            report = dict(
                status=status, telemetry=provider.telemetry[-1:], decisions=decisions, material=material
            )
            write(folder / (name + "-report.json"), report, new=True)
            print(name, status["status"], sum(bool(d["id"]) for d in decisions), flush=True)
            code = (provider.telemetry[-1] if provider.telemetry else {}).get("error", "")
            if code and any(
                s in code for s in ("HTTP_401", "HTTP_403", "HTTP_429", "CREDIT", "INSUFFICIENT")
            ):
                break
    finally:
        worker.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--allow-five-paid-preparations", action="store_true", required=True)
    args = parser.parse_args()
    run(args.out)
