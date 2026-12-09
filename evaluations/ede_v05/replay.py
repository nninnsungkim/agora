#!/usr/bin/env python3
"""Export a deterministic, synthetic timed-text event stream for the sample full conversation.
Does NOT invoke a model, synthesize audio, or measure real-world latency.
"""
import argparse, json
from pathlib import Path
ROOT=Path(__file__).parent

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',default=str(ROOT/'full_conversation_replay_events.jsonl'))
    args=p.parse_args()
    data=json.loads((ROOT/'full_conversation_replay_FC01.json').read_text(encoding='utf-8'))
    checks={c['after_turn_id']:c for c in data['checkpoints']}
    events=[]
    for turn in data['turns']:
        events.append({'event_type':'TRANSCRIPT_FINAL','session_id':data['session_id'],
           'turn_id':turn['turn_id'],'speaker':turn['speaker'],'text':turn['text'],
           'media_start_ms':turn['start_ms'],'media_end_ms':turn['end_ms'],
           'simulated':True,'note':'These are synthetic reference transcripts, not real streaming STT arrivals'})
        if turn['turn_id'] in checks:
            events.append({'event_type':'EVALUATION_CHECKPOINT','session_id':data['session_id'],
                'media_at_ms':turn['end_ms'],'simulated':True,
                'checkpoint':checks[turn['turn_id']]})
    with Path(args.out).open('w',encoding='utf-8') as f:
        for e in events:f.write(json.dumps(e,ensure_ascii=False)+'\n')
    print(f'Wrote {len(events)} simulated replay events ({len(data["turns"])} turns, {len(checks)} checkpoints): {args.out}')

if __name__=='__main__':main()
