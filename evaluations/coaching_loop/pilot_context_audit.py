"""Measure provider input growth across complete development excerpts, without a model call."""
import argparse
import json
import os
from pathlib import Path
from unittest.mock import patch

from src.ede.guided_reasoner import GuidedReasoner
from src.ede.references import pack_turn_references
from .returning_glance_fresh import ROOT, checkpoint, digest, load_cases


def conversations():
    for case, topic, _ in load_cases():
        yield case['id'], topic, case['turns'], 'parent-child'
    tutoring = ROOT / '.local/evaluations/authentic-conversations-20261115/replay-inputs'
    sources = [ROOT/'evaluations/coaching_loop/development_sources/black-box-parent-daughter.json',
               *(tutoring/f'{name}.json' for name in ('area','angles','fractions'))]
    for path in sources:
        data = json.loads(path.read_bytes())
        turns = [dict(id=f"t{t['original_turn_number']}", role=data['role_mapping'][t['role']].split()[0],
                      text=t['text'], at_ms=t['end_ms'], start_ms=t['start_ms'])
                 for t in data['source_turns']]
        yield data['id'], data['topic'], turns, 'tutoring' if path.parent == tutoring else 'parent-child'


class PacketCaptured(Exception):
    pass


def audit():
    results = []
    with patch.dict(os.environ, {'OPENAI_API_KEY':'offline-only'}):
        coach = GuidedReasoner(allow_paid_api=True, max_calls=0, enable_search=False)
        for case_id, topic, turns, setting in conversations():
            measurements = []
            times = list(range(12, len(turns), 12)) + [len(turns)]
            for size in times:
                rows = turns[:size]
                engine, snap = checkpoint(coach, topic, rows, case_id)
                received = []

                def capture(packet, **options):
                    if options.get('task') != 'COACHING':
                        raise AssertionError('Unexpected worker path')
                    received.append(packet)
                    raise PacketCaptured()

                with patch.object(coach.provider, 'request', capture):
                    try:
                        coach.reason(snap)
                    except PacketCaptured:
                        pass
                packet, = received
                projected = packet['session_evidence']
                by_id = {r['id']:r for r in rows}
                ids = [t['turn_id'] for t in projected]
                if ids != [r['id'] for r in rows if r['id'] in set(ids)] or any(
                        by_id[t['turn_id']]['text'] != t['text'] or by_id[t['turn_id']]['role'] != t['speaker']
                        for t in projected):
                    raise ValueError('Unexpected input, order, words or roles.')
                if len(engine.state.snapshot(snap['now_ms'])['session_evidence']) != len(rows):
                    raise ValueError('Transcript was lost from authoritative state.')
                wire, _ = pack_turn_references(packet)
                encoded = json.dumps(wire, ensure_ascii=False, separators=(',', ':')).encode()
                measurements.append(dict(input_turns=size, sent_turns=len(ids), payload_bytes=len(encoded),
                                         last_turn=ids[-1], sent_id_hash=digest(ids)))
            results.append(dict(source=case_id, setting=setting, turn_count=len(turns),
                                source_hash=digest(turns), samples=measurements))
    return dict(mode='OFFLINE_CONFIRMED_PREFIXES_CURRENT_STACK_GENERATION',
                measure='UTF-8 bytes of serialized model input excluding fixed instructions and output schema',
                calls=0, outcomes=None, results=results)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    result=audit()
    args.out.parent.mkdir(exist_ok=True,parents=True)
    with args.out.open('x', encoding='utf-8') as stream:
        json.dump(result,stream,indent=2)
    print([(r['source'],r['turn_count'],r['samples'][-1]['payload_bytes']) for r in result['results']])
