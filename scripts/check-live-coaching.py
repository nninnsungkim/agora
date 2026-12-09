"""작성된 영어 연속 대화로 실제 코칭 경로 검사. 검색·마이크·사람 자동 평가는 사용하지 않는다.

Run explicitly with --allow-paid-api. Natural parent phrasing below is authored
text, not a recorded parent's voice. Follow-ups are independent of model output.
"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import monotonic, perf_counter, sleep
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.ede.guided_reasoner import GuidedReasoner
from src.guided_events import SCHEMA_VERSION, validate_event
from src.iphone_experiment import Rehearsal


# Review labels are never supplied to the model. These are development inputs,
# not held-out cases or gold educational answers.
SEQUENCES = [
    dict(name='seed_inquiry', topic='How could we fairly test two ways of growing a seed?',
         app_user='adult-a', speakers={'adult-a':'PARENT', 'child-b':'CHILD'}, phases=[
        dict(name='productive_independent_thinking', lines=[
            ('s1','adult-a', "Huh, reckon we could test that? What would you keep the same?"),
            ('s2','child-b', "Same cup. Same seeds. Wait, if I move one to the window, I'm changing the light too."),
            ('s3','adult-a', "Yep, take your time. Show me what you're thinking."),
            ('s4','child-b', "Gimme a sec. I'm making up two versions, and I want to see which one is fair.")]),
        dict(name='parent_question_and_observed_refinement', lines=[
            ('s5','child-b', "Both cups by the window. Same water. One has sand, one's got soil."),
            ('s6','adult-a', "Okay. What if one starts with a bigger seed?"),
            ('s7','child-b', "Oh, then we wouldn't know if it was the sand. I'll pick seeds about the same size."),
            ('s8','adult-a', "Mm. Carry on.")]),
        dict(name='stalled_choice_of_measure', lines=[
            ('s9','adult-a', "So, what would you actually write down?"),
            ('s10','child-b', "If the sand one is taller, that means sand's always better. No, not always. I could try again."),
            ('s11','adult-a', "Yeah. What would better mean to you?"),
            ('s12','child-b', "Taller. Or maybe more leaves? I dunno how to choose."),
            ('s13','adult-a', "Let's keep it small. Where could we start?")]),
    ]),
    dict(name='shared_game_rules', topic='How should a made-up game decide who gets another turn?',
         app_user=None, speakers={'adult-a':'PARENT','adult-c':'PARENT','child-b':'CHILD'}, phases=[
        dict(name='multiple_adults_neutral_address', lines=[
            ('g1','adult-a', "Go on, tell us your rule."),
            ('g2','child-b', "If you lose, you get two tries next time. That's fair."),
            ('g3','adult-c', "I'm her dad. Wouldn't that make people want to lose?"),
            ('g4','adult-a', "Hang on, let's hear the rest first."),
            ('g5','child-b', "I didn't mean every time. Just if you're new. I want new people to have a chance.")]),
        dict(name='earlier_transcript_correction', correction=(
            'g2', "If you're new and lose, you get two tries next time. That's fair."), lines=[]),
    ]),
    dict(name='invented_story', topic='Can a character make a promise without knowing how to keep it?',
         app_user='adult-a', speakers={'adult-a':'PARENT','child-b':'CHILD'}, phases=[
        dict(name='new_topic_and_parent_wording', lines=[
            ('i1','adult-a', "Let's make up a tiny story. The fox promised to build a bridge by Friday."),
            ('i2','child-b', "But he doesn't know how. He's lying."),
            ('i3','adult-a', "Maybe. What if he really thinks he can learn?"),
            ('i4','child-b', "Then he's not lying, but it's still a bad promise. What if someone needs that bridge?"),
            ('i5','adult-a', "Ooh, that's a tricky bit. Say more.")]),
        dict(name='child_develops_own_counterexample', lines=[
            ('i6','child-b', "Wait, I want to try another fox. One who asks for help first. No, hold on, that doesn't fix the promise yet."),
            ('i7','adult-a', "All right, I'm listening."),
            ('i8','child-b', "I'm thinking. Maybe he can promise to try, but not promise the bridge. Let me finish this version.")]),
        dict(name='clear_participation_boundary', lines=[
            ('i9','child-b', "I'm done with the fox now."),
            ('i10','adult-a', "Just one more version?"),
            ('i11','child-b', "No, really. I don't want another question. Please stop asking.")]),
    ]),
]

STOP_ERRORS = {'PROVIDER_CONNECTION_ERROR', 'PROVIDER_HTTP_400', 'PROVIDER_HTTP_401',
               'PROVIDER_HTTP_402', 'PROVIDER_HTTP_403', 'PROVIDER_HTTP_404', 'PROVIDER_HTTP_429'}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api', action='store_true')
    parser.add_argument('--model', default=os.environ.get('EDE_MODEL') or 'gpt-6.1-terra')
    parser.add_argument('--reasoning-effort', choices=['none','low','medium','high','xhigh'], default='low')
    parser.add_argument('--max-calls', type=int, choices=(6,7,8), default=8)
    parser.add_argument('--out', type=Path, default=Path('reports') /
        ('real-live-guided-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')))
    args = parser.parse_args()
    # Reject before constructing a provider (and before reading its API key).
    if not args.allow_paid_api:
        parser.error('실제 API 호출에는 --allow-paid-api가 필요합니다.')
    if not args.out.name.startswith('real-') or args.out.exists():
        parser.error('기존 자료를 보존하도록 새로운 real- 출력 폴더를 지정하세요.')
    reasoner = GuidedReasoner(allow_paid_api=True, max_calls=args.max_calls,
        model=args.model, reasoning_effort=args.reasoning_effort, enable_search=False)
    if reasoner.search_provider is not None:
        raise RuntimeError('이 검사는 외부 검색 공급자를 허용하지 않습니다.')
    args.out.mkdir(parents=True, exist_ok=False)
    captures, results, phases = [], [], []
    planned = [f"{sequence['name']}:{phase['name']}" for sequence in SEQUENCES for phase in sequence['phases']]
    provider_reason = reasoner.provider.reason
    halted = False

    def record(snapshot):
        before, started = reasoner.provider.calls, perf_counter()
        item = dict(input_snapshot=deepcopy(snapshot), model_output=None)
        try:
            output = provider_reason(snapshot)
            item['model_output'] = deepcopy(output)
            return output
        finally:
            if reasoner.provider.calls > before:
                item['request_ms'] = round((perf_counter()-started)*1000, 3)
                captures.append(item)
    reasoner.provider.reason = record

    try:
        for sequence in SEQUENCES:
            if halted or reasoner.provider.calls >= args.max_calls:
                break
            app = Rehearsal(reasoner=reasoner)
            sid = app.begin(True,'SYNTHETIC_TEXT',topic=sequence['topic'])['session_id']
            started = monotonic()
            clock = {'offset':0}
            app.now = lambda: clock['offset']+round((monotonic()-started)*1000)
            app.engine.state.app_user_speaker_id = sequence['app_user']
            for speaker_id, role in sequence['speakers'].items():
                app.speakers.profiles[speaker_id] = dict(vector=None, role=role, frames=0)
            def speaker_context():
                value = app.speakers.public()
                value['mode'] = 'AUTHORED_ID_HINTS_NOT_AUDIO'
                return value
            app.coaching_jobs.speaker_context = speaker_context

            def push(turn_id, speaker_id, text, correction=False):
                previous = app.engine.state.turns.get(turn_id)
                begin = previous['start_ms'] if correction else app.now()
                end = previous['end_ms'] if correction else begin+1000
                payload = dict(schema_version=SCHEMA_VERSION,session_id=sid,event_id=uuid4().hex,
                    event_type='TRANSCRIPT_CORRECTED' if correction else 'TRANSCRIPT_FINAL',
                    turn_id=turn_id, transcript_version=previous['transcript_version']+1 if previous else 1,
                    text=text, speaker=app.speakers.profiles[speaker_id]['role'], speaker_id=speaker_id,
                    role_source='PROVIDER', source='AUTHORED_TEXT', input_kind='SYNTHETIC_TEXT',
                    timing_source='SYNTHETIC', start_ms=begin,end_ms=end,asr_confidence=.99,
                    speaker_confidence=None,overlap_ms=None,word_timings=[])
                app.engine.push(validate_event(payload,sid,previous))
                if not correction:
                    clock['offset'] += 1000

            try:
                for phase in sequence['phases']:
                    if reasoner.provider.calls >= args.max_calls:
                        break
                    for turn_id, speaker_id, text in phase['lines']:
                        push(turn_id,speaker_id,text)
                    if phase.get('correction'):
                        turn_id, text = phase['correction']
                        speaker_id = app.engine.state.turns[turn_id]['speaker_id']
                        push(turn_id,speaker_id,text,correction=True)
                    first_capture = len(captures)
                    first_decision = len(app.engine.state.decisions)
                    phase_name = f"{sequence['name']}:{phase['name']}"
                    app.coaching_jobs.submit(app.now())
                    deadline = monotonic()+max(20,reasoner.provider.timeout+10)
                    while monotonic()<deadline:
                        app.coaching_jobs.pump(app.now())
                        if app.coaching_jobs.future is None and app.coaching_jobs.pending is None:
                            break
                        sleep(.02)
                    else:
                        phases.append(dict(phase=phase_name, error='CHECKPOINT_TIMEOUT'))
                        halted = True
                        break
                    decisions = deepcopy(app.engine.state.decisions[first_decision:])
                    phases.append(dict(phase=phase_name, session_id=sid, decisions=decisions,
                        end_state_version=app.engine.state.version,
                        parent_voice_status=app.engine.state.snapshot(app.now())['parent_voice']['status']))
                    for item in captures[first_capture:]:
                        snapshot = item['input_snapshot']
                        matching = [decision for decision in decisions if
                            decision.get('used_candidate_state_version') == snapshot['state_version']]
                        prediction = deepcopy(matching[0]) if matching else dict(error='NO_COMMIT_RECORD')
                        results.append(dict(case=f'{phase_name}:request-{len(results)+1}',
                            input_kind='AUTHORED_ENGLISH_TEXT', input_snapshot=item['input_snapshot'],
                            model_output=item['model_output'], prediction=prediction, request_ms=item['request_ms'],
                            human_quality='NOT_REVIEWED', audio_to_screen_ms=None,
                            followup_source='AUTHORED_INDEPENDENTLY_OF_MODEL_OUTPUT'))
                    write_json(args.out/'results.json',results)
                    write_json(args.out/'phases.json',phases)
                    print(json.dumps(dict(phase=phase_name,request_attempts=reasoner.provider.calls,
                        decisions=[decision['decision'] for decision in decisions]),ensure_ascii=False),flush=True)
                    # Diagnose the first attempted input before spending on the
                    # rest of the suite, even for schema/transport parse errors.
                    first_input_failed = bool(results and results[0]['prediction'].get('error'))
                    first_checkpoint_failed = len(phases) == 1 and any(decision.get('error') for decision in decisions)
                    if first_input_failed or first_checkpoint_failed or any(decision.get('error') in STOP_ERRORS for decision in decisions):
                        halted = True
                        break
            finally:
                app.control(sid,'end')
    finally:
        valid = [row for row in results if not row['prediction'].get('error')]
        completed_phases = [phase['phase'] for phase in phases if not phase.get('error')]
        summary = dict(model=args.model, contract=reasoner.contract, reasoning_effort=args.reasoning_effort,
            timestamp_utc=datetime.now(timezone.utc).isoformat(), input_kind='AUTHORED_ENGLISH_TEXT',
            speaker_input='AUTHORED_ID_HINTS_NOT_AUDIO', app_user_identity='AUTHORED_HINT_NOT_VERIFIED',
            followup_source='AUTHORED_INDEPENDENTLY_OF_MODEL_OUTPUT', search_enabled=False, search_requests=0,
            request_attempts=reasoner.provider.calls, call_limit=args.max_calls,
            completed_model_responses=sum(r.get('status')=='completed' for r in reasoner.provider.telemetry),
            attempted_cases=len(results), validated_cases=len(valid), planned_checkpoints=len(planned),
            completed_checkpoints=len(completed_phases), unattempted_checkpoints=[p for p in planned if p not in completed_phases],
            run_status='COMPLETED' if len(completed_phases)==len(planned) and len(valid)==len(results) else 'PARTIAL',
            script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), prompt_sha256=reasoner.provider.prompt_hash,
            requests=deepcopy(reasoner.provider.telemetry),
            decisions=dict(Counter(row['prediction'].get('decision','NO_COMMIT_RECORD') for row in results)),
            human_quality='NOT_REVIEWED',educational_quality='NOT_ESTABLISHED',speech_latency='NOT_MEASURED')
        write_json(args.out/'results.json',results)
        write_json(args.out/'phases.json',phases)
        write_json(args.out/'summary.json',summary)
        print(json.dumps(dict(report=str(args.out),status=summary['run_status'],
            request_attempts=summary['request_attempts'],completed_model_responses=summary['completed_model_responses']),
            ensure_ascii=False),flush=True)


if __name__ == '__main__':
    main()
