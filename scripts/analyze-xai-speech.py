"""Offline analysis of recorded real xAI responses, including completion-flush repair."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.xai_speech import replay_stream_events, final_turn_events
from src.speech_errors import SpeechProviderError
from src.iphone_experiment import Rehearsal
from src.stt_diagnostics import matched_word_speakers,streaming_latency
from src.voice_benchmark import word_errors,word_error_alignment


def state_check(result):
    """Offline ingestion check; absent ASR confidence stays absent."""
    app=Rehearsal();sid=app.begin(True)['session_id'];app.now=lambda:190000
    try:
        events=final_turn_events(result,sid)
        for event in events: app.ingest(sid,event)
        return dict(status='INGESTED',turns=len(events),state_version=app.engine.state.version,
            displayed_guidance=len(app.engine.state.display_history),asr_reliability=app.engine.state.controls['asr_reliability'],
            parent_child_roles='NOT_EVALUATED_PUBLIC_ADULT_VOICES',quality_confidence='NOT_INVENTED')
    except SpeechProviderError as exc: return dict(status='NOT_INGESTED',reason=str(exc))
    finally: app.control(sid,'end')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
    if args.out.exists(): parser.error('Use a new output directory.')
    plan=json.loads((args.run/'plan.json').read_text(encoding='utf-8'))
    inputs={f['id']:f for f in plan['fixtures']}
    previous=json.loads((args.run/'results.json').read_text(encoding='utf-8'))
    summary=json.loads((args.run/'summary.json').read_text(encoding='utf-8'))
    baseline=json.loads((ROOT/'reports/real-audio-ami-20261107/asr.json').read_text(encoding='utf-8'))
    references={c['meeting']:c['reference_words'] for c in baseline['clips']}
    args.out.mkdir(parents=True);rows=[]
    for row in previous:
        fixture=inputs[row['id']];result=row['result'];repaired=False
        if row['mode']=='STREAM':
            path=args.run/(row['id']+'-stream-events.jsonl')
            events=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line]
            normalized=replay_stream_events(events,fixture['duration'])
            repaired=result['text']!=normalized['text'];result=dict(normalized,telemetry=result['telemetry'])
        scores=word_errors(fixture['reference'],result['text'])
        output=dict(id=row['id'],dataset=row['dataset'],mode=row['mode'],word_errors=scores,result=result,
            alignment=word_error_alignment(fixture['reference'],result['text']),
            client_empty_flush_aggregation_repaired=repaired,
            normalized_status='COMPLETED' if result['text'].strip() else 'EMPTY_TRANSCRIPT',
            engine_state_check=state_check(result),
            original_artifact=str(args.run),new_model_calls=0,
            native_speaker_count=len({w['speaker'] for w in result['words'] if w.get('speaker') is not None}))
        if row['mode']=='STREAM': output['latency']=streaming_latency(result['events'])
        if row['id'] in references: output['speaker_diagnostic']=matched_word_speakers(references[row['id']],result['words'])
        rows.append(output)
        print(json.dumps(dict(id=row['id'],mode=row['mode'],wer=scores['wer'],repaired=repaired)),flush=True)
    aggregates=[]
    for dataset in sorted({r['dataset'] for r in rows}):
        for mode in ('REST','STREAM'):
            group=[r for r in rows if r['dataset']==dataset and r['mode']==mode]
            n=sum(r['word_errors']['reference_words'] for r in group);e=sum(r['word_errors']['errors'] for r in group)
            aggregates.append(dict(dataset=dataset,mode=mode,clips=len(group),reference_words=n,errors=e,wer=e/n if n else None))
    (args.out/'results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    (args.out/'summary.json').write_text(json.dumps(dict(aggregates=aggregates,
        model=plan['model'],real_call_count=summary['attempts'],additional_paid_calls_for_repair=0,
        source_run=str(args.run),normalization='Finalized timed words; interims never promoted.',
        current_microphone_default='UNCHANGED',child_audio='NOT_USED',human_evaluation='NOT_COMPLETED',
        perfect_accuracy='NOT_ESTABLISHED'),indent=2),encoding='utf-8')


if __name__=='__main__': main()
