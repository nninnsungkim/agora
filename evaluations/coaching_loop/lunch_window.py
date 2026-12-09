"""Matched continuation probe of the source's 09:32 child turn in Guided.

Restore source history only. The usual worker receives the target as a new
final; no target question, example response or earlier card goes in its prompt.
"""
import argparse
from pathlib import Path

from . import lunch_replay
from .lunch_source import SOURCE, lunch_schedule, tape_digest
from src.ede.reasoner import ProviderError


TARGET = 't96'
TARGET_TEXT = "I've checked like three days in a row."
PREFIX_COUNT = 95
LAST_TURN = 117
TARGET_ARRIVAL = 572_000


class WindowCapture(lunch_replay.LunchCapture):
    def request(self, value, **options):
        if not self.run['requests']:
            # Do not spend on a mismatched first snapshot; the guard is purely
            # diagnostic and never edits the prompt or a review decision.
            evidence = {turn['turn_id']: turn for turn in value.get('session_evidence', [])}
            target = evidence.get(TARGET, {})
            if not (options.get('task') == 'COACHING' and value.get('latest_turn_id') == TARGET
                    and target.get('text') == TARGET_TEXT and target.get('speaker') == 'CHILD'
                    and all(int(tid[1:]) <= PREFIX_COUNT+1 for tid in evidence)):
                self.failure = 'FIRST_REQUEST_DID_NOT_MATCH_PUBLIC_T96_NO_SEND'
                raise ProviderError(self.failure)
        return super().request(value, **options)


class Continuation:
    capture = WindowCapture

    @staticmethod
    def protocol(case, limit):
        if not 1 <= limit <= 6:
            raise ValueError('The continuation probe permits at most six requests per arm')
        turns = case['source_turns'][:LAST_TURN]
        if not (turns[PREFIX_COUNT]['release_ms'] == TARGET_ARRIVAL
                and turns[PREFIX_COUNT]['text'] == TARGET_TEXT
                and turns[PREFIX_COUNT-1]['release_ms'] == TARGET_ARRIVAL-1000):
            raise ValueError('The locked source cutoff changed')
        # A new coaching session at this cutoff: history contains real turns
        # and no prior cards, previous jobs, scope verdicts or cadence state.
        case['source_turns'] = turns
        case['source']['tape_sha256'] = tape_digest(turns)
        case['history_clock_ms'] = TARGET_ARRIVAL-500
        end = turns[-1]['release_ms']
        case.update(trial_window_ms=end+31000, capture_window_ms=end+100000,
                    timeline_origin='Original video; t1–t95 restored, t96 onward live',
                    source_duration_ms=end)
        return case

    @staticmethod
    def load_history(case, engine, sid, anchor, now):
        prefix = lunch_schedule(case, sid, anchor)[:PREFIX_COUNT]
        if prefix[-1][0] >= now or engine.state.display_history or engine.state.turns:
            raise ValueError('Require strictly past data and an empty display history')
        for received, payload in prefix:
            engine.push(dict(payload, received_at_ms=received))
        return len(prefix)

    @staticmethod
    def schedule(case, sid, anchor):
        return lunch_schedule(case, sid, anchor)[PREFIX_COUNT:]

    @staticmethod
    def summary(row, case):
        anchor = row['scheduled_opportunity_at_ms']
        first = row['requests'][0] if row['requests'] else {}
        packet = first.get('input', {})
        expected = lunch_schedule(case, next(e['session_id'] for e in row['events']
                                    if e.get('event_type') == 'TRANSCRIPT_FINAL'), anchor)
        events = [e for e in row['events'] if e.get('event_type') == 'TRANSCRIPT_FINAL']
        keys = ('turn_id', 'speaker', 'speaker_id', 'role_source', 'text', 'start_ms',
                'end_ms', 'timing_source', 'source', 'asr_confidence', 'speaker_confidence')
        prefix_exact = len(events)>=PREFIX_COUNT and all(
            all(e.get(k)==p.get(k) for k in keys) and e.get('received_at_ms')==receipt
            for e,(receipt,p) in zip(events[:PREFIX_COUNT],expected[:PREFIX_COUNT]))
        feed_exact = [x['event']['turn_id'] for x in row['feed']] == [
            p['turn_id'] for _,p in expected[PREFIX_COUNT:]]
        return dict(prefix_count=row['preloaded_turn_count'], prefix_exact=prefix_exact,
            prefix_latest='t95', live_source_starts_at=TARGET, live_source_ends_at=f't{LAST_TURN}',
            live_delivery_order_exact=feed_exact, first_task=first.get('task'),
            first_input_latest=packet.get('latest_turn_id'),
            first_input_evidence_ids=[t['turn_id'] for t in packet.get('session_evidence',[])],
            first_dispatch_video_s=(first['started_at_ms']-anchor)/1000 if first else None,
            first_target_delivery_video_s=(row['feed'][0]['received_response_ms']-anchor)/1000
                                         if row['feed'] else None,
            previous_cards_and_cadence_restored=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--arm', choices=['before','after','fixture'], required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--allow-paid-api', action='store_true')
    modes.add_argument('--fixture', action='store_true')
    args = parser.parse_args()
    lunch_replay.run(args.source, args.out, args.arm, 6, args.allow_paid_api, window=Continuation)
