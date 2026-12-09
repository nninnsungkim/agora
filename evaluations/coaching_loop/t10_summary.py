"""Audit pair parity, source chronology and usage from a completed routing experiment."""
import argparse
from collections import Counter
import json
from pathlib import Path
from .t10_routing import CASES


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def check_chronology(trial):
    """Verify sourced utterances in coaching and scope packets against received revisions."""
    finals = [event for event in trial['events']
              if event.get('event_type') in ('TRANSCRIPT_FINAL', 'TRANSCRIPT_CORRECTED')]
    checked = 0
    for call in trial['requests']:
        latest = {event['turn_id']: event for event in finals
                  if event['received_at_ms'] <= call['started_at_ms']}
        packet = call['input']
        groups = [packet.get(key, []) for key in
                  ('session_evidence', 'previous_turns', 'new_turns', 'earlier_answer_turns')]
        groups.append(packet.get('inquiry_context', {}).get('anchor_turns', []))
        for group in groups:
            for turn in group:
                original = latest[turn['turn_id']]
                assert turn['text'] == original['text']
                if 'transcript_version' in turn:
                    assert turn['transcript_version'] == original['transcript_version']
                checked += 1
    return checked


def cost(usage):
    details=usage['input_tokens_details']
    writes=details['cache_write_tokens_details']
    short=writes['ttl_30m_tokens']
    long=writes['ttl_12h_tokens']
    cached=details['cached_tokens']
    retained=usage['input_tokens']-cached-short-long
    if min(retained,cached,short,long)<0 or short+long!=details['cache_write_tokens']:
        raise ValueError('Unexpected provider cache-accounting buckets')
    amounts=dict(input_uncached=retained, cache_read=cached, write_30m=short, write_12h=long,
                 output=usage['output_tokens'])
    return amounts,(retained + cached*.05 + short*1.25 + long*2.5 + usage['output_tokens']*5)/1000000


def run(path):
    cases=read(CASES)['cases']
    ledger=read(path/'ledger.json')
    rows=read(path/'results.json')
    assert len(rows)==2*len(cases)
    attempts=ledger['request_log']
    assert len(attempts)<=ledger['limit']
    by_run=Counter((a['case_id'],a['arm']) for a in attempts)
    summary={}
    totals={'current':Counter(),'settle':Counter()}
    for case in cases:
        pair=[r for r in rows if r['case']==case['id']]
        assert len(pair)==2 and {r['arm'] for r in pair}==set(totals)
        assert len({r['fixed_events_sha256'] for r in pair})==1
        for row in pair:
            arm=row['arm']
            sent=by_run[case['id'],arm]
            checked=check_chronology(read(path/(case['id']+'-'+arm)/'trial.json'))
            assert sent==len(row['calls'])<=case['max_requests'][arm] and row['future_leaks']==0
            telemetry={v['response_id']:v for call in row['calls'] for v in call['telemetry'] if v.get('response_id')}
            billed=None
            if ledger['mode']=='REAL_MODEL':
                assert len(telemetry)==sent
                billed=0
                for info in telemetry.values():
                    amounts,estimate=cost(info['usage'])
                    totals[arm].update(amounts)
                    billed+=estimate
                totals[arm]['estimated_usd']+=billed
            totals[arm]['calls']+=sent
            frames=[dict(text=c['message'],visible_lead=c['lead'],at_ms=c['frame_ms'],
                since_target_ms=c['target_to_frame_ms'],ready_ms=c['ready_ms'],
                ready_source=c['ready_source'],source=c['source'],selected=c['prepared_id'],
                ack=c['rendered']) for c in row['cards']]
            assert all(c['at_ms'] is not None and c['ack'] for c in frames)
            key=case['id']+'/'+arm
            summary[key]=dict(frames=frames,calls=sent,estimated_usd=billed,
                provider_tasks=[c['task'] for c in row['calls']],model_claims=[c['message'] for c in row['calls']],
                budget_blocks=len(row['blocked']),checked_evidence_occurrences=checked,
                asserted_final_during_work=row['feed'][-1]['during_call'],
                settle_started_ms=row.get('settle_started_ms'),settle_released_ms=row.get('settle_released_ms'),
                expected=case['useful'])
    assert sum(t['calls'] for t in totals.values())==len(attempts)
    result=dict(mode=ledger['mode'],pairs=summary,totals=totals,
        pricing_source='https://developers.openai.com/api/docs/models/gpt-6.1-terra',
        actual_invoice_usd=None,invoice_note='Only token usage and standard model rates available to the API client.')
    (path/'summary.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path',type=Path)
    args=parser.parse_args()
    print(json.dumps(run(args.path)['totals']))
