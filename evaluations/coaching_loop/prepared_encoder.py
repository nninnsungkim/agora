"""Evaluate local semantic retrieval against frozen preparation and unexposed child turns."""

import argparse
import json
from pathlib import Path
from time import perf_counter

from src.ede.prepared_semantics import Encoder


def rank(report, encoder):
    from itertools import product

    import numpy as np

    lines = []
    branches = []
    for option in report["material"]:
        for b in option["possibilities"]:
            start = len(lines)
            lines.extend(" ".join(parts) for parts in product(*b["units"]))
            branches.append((b, start, len(lines)))
    vectors = encoder.encode(lines)
    results = []
    for decision in report["decisions"]:
        scores = vectors @ encoder.encode([decision["text"]])[0]
        ranked = []
        for b, start, end in branches:
            best = start + int(np.argmax(scores[start:end]))
            ranked.append(dict(score=round(float(scores[best]), 4), match=lines[best], card=b["question"]))
        results.append(
            dict(
                text=decision["text"],
                category=decision["category"],
                neighbors=sorted(ranked, key=lambda r: r["score"], reverse=True)[:2],
            )
        )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    args = parser.parse_args()
    encoder = Encoder(args.encoder)
    results = {
        p.name.split("-")[0]: rank(json.loads(p.read_text(encoding="utf-8")), encoder)
        for p in sorted(args.folder.glob("*-report.json"))
    }
    (args.folder / "local-encoder-neighbors.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    from src.ede.prepared_cards import active_investigations, choose_investigation
    from src.ede.prepared_semantics import PreparedIndex
    from tests.test_prepared_transfer import CASES, edge_delivery, snapshot

    guarded = []
    positive = {}
    for topic, opening, *_ in CASES:
        report = json.loads((args.folder / (topic + "-report.json")).read_text(encoding="utf-8"))
        options = active_investigations(
            dict(prepared_investigations=report["material"]), "ko" if topic == "ink" else "en"
        )
        start = perf_counter()
        index = PreparedIndex(encoder, options)
        build_ms = round(1000 * (perf_counter() - start), 2)
        for decision in report["decisions"]:
            start = perf_counter()
            selected = choose_investigation(
                snapshot(opening, decision["text"]), options, semantic_index=index
            )
            row = dict(
                topic=topic,
                text=decision["text"],
                category=decision["category"],
                previous=decision["card"],
                card=selected["move"] if selected else None,
                preparation_index_ms=build_ms,
                selection_ms=round(1000 * (perf_counter() - start), 2),
            )
            guarded.append(row)
            if row["card"]:
                print(topic, row["category"], row["text"], row["card"], flush=True)
                positive.setdefault(topic, (report["material"], row))
    (args.folder / "guarded-local-selection.json").write_text(
        json.dumps(guarded, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if args.edge:
        rendered = edge_delivery(positive)
        (args.folder / "edge-generated-cards.json").write_text(
            json.dumps(rendered, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(rendered)
