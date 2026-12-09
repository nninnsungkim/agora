"""합성 영어 사실 질문의 실제 조회→최신 맥락 재판단. 최대 모델 2회·검색 1회."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import monotonic, sleep
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from src.ede.web_search import OpenAIWebSearch


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--out',type=Path,default=Path('reports')/('real-live-knowledge-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')))
    args=parser.parse_args()
    if not args.allow_paid_api: parser.error('실제 호출에는 --allow-paid-api가 필요합니다.')
    if args.out.exists() or not args.out.name.startswith('real-'): parser.error('새 real- 출력 폴더가 필요합니다.')
    search=OpenAIWebSearch(allow_paid_api=True,max_calls=1)
    reasoner=GuidedReasoner(allow_paid_api=True,max_calls=2,reasoning_effort='low',search_provider=search)
    engine=Engine(ConversationState('probe-'+uuid4().hex,topic='Why does the Moon appear to change shape?'),reasoner)
    engine.controls(consent_active=True)
    lines=[('PARENT','adult',"Hang on, I'm not sure either. Let's get that bit right."),
           ('CHILD','child',"Why does the Moon look like a slice sometimes? Does part of it actually disappear?"),
           ('PARENT','adult',"What actually causes the shape we see? I need a short accurate explanation, not just another question.")]
    for i,(role,sid,text) in enumerate(lines):
        engine.push(dict(turn_id=f't{i+1}',speaker=role,speaker_id=sid,text=text,start_ms=i*1000,
                         end_ms=(i+1)*1000,asr_confidence=.99,input_kind='SYNTHETIC_TEXT',source='AUTHORED_TEXT'))
    start=monotonic(); now=lambda:3000+round((monotonic()-start)*1000)
    original=reasoner.provider.reason; captures=[]; rows=[]
    def record(snapshot):
        value=original(snapshot); captures.append(deepcopy(value)); return value
    reasoner.provider.reason=record
    args.out.mkdir(parents=True)
    def checkpoint(label):
        captures.clear(); snapshot=engine.state.snapshot(now())
        candidate=engine.prepare_snapshot(snapshot); prediction=engine.commit(candidate,now())
        row=dict(case=label,input_kind='AUTHORED_ENGLISH_TEXT',input_snapshot=snapshot,
                 model_output=captures[-1] if captures else None,prediction=prediction,
                 human_quality='NOT_REVIEWED',audio_to_screen_ms=None)
        rows.append(row); save()
        print(json.dumps(dict(case=label,decision=prediction['decision'],reasons=prediction['reason_codes'],
                              error=prediction.get('error')),ensure_ascii=True),flush=True)
        return prediction
    def save():
        summary=dict(input_kind='AUTHORED_ENGLISH_TEXT',contract='guidance.v1.2',model=reasoner.provider.model,
            completed_model_responses=sum(t.get('status')=='completed' for t in reasoner.provider.telemetry),
            request_attempts=reasoner.provider.calls,search_attempts=search.calls,
            requests=reasoner.provider.telemetry,search_requests=search.telemetry,
            research=engine.research.diagnostics(),educational_quality='NOT_ESTABLISHED',
            human_reviews=0,speech_latency='NOT_MEASURED',script='check-live-knowledge.py')
        (args.out/'results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        (args.out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    try:
        first=checkpoint('initial-factual-question')
        if not first.get('error') and engine.research.diagnostics()['auto_calls']:
            deadline=monotonic()+20
            while monotonic()<deadline:
                if engine.refresh_knowledge(now()):
                    checkpoint('rejudge-after-lookup'); break
                if not engine.research.diagnostics()['pending']: break
                sleep(.02)
        save()
        print(json.dumps(dict(report=str(args.out),model_calls=reasoner.provider.calls,search_calls=search.calls)),flush=True)
    finally: engine.close()


if __name__=='__main__': main()
