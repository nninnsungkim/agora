"""Explicit paid session-creation probe: at most three prompts, no audio/history or retries."""
import argparse
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.session_starters import SessionWorkshop
from src.ede.guided_reasoner import GuidedReasoner

CASES = [
    'My child asked why boats float. We want to talk about that real question, not a fictional story or debate.',
    'We just finished a book and want to talk about the ending. I have not given you the title or plot. Do not turn this into a lesson or dilemma.',
    'We want to make a marble run together. Help us begin with what my child wants to build, without prescribing a finished project.',
]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cases',type=Path,help='Optional JSON array of 1–3 prompts; otherwise use the original three cases.')
    args=parser.parse_args()
    if not args.allow_paid_api:parser.error('Explicit paid-call authorization is required.')
    cases=json.loads(args.cases.read_text(encoding='utf-8')) if args.cases else CASES
    if not isinstance(cases,list) or not 1<=len(cases)<=3 or any(not isinstance(p,str) or not 1<=len(p.strip())<=1200 for p in cases):
        parser.error('Provide 1–3 nonempty prompts of at most 1,200 characters.')
    args.output.mkdir(parents=True,exist_ok=True)
    journal=args.output/'real-generations.jsonl'
    if journal.exists():parser.error('This run already exists. Never repeat a paid probe implicitly.')
    provider=GuidedReasoner(allow_paid_api=True,max_calls=len(cases),context_enabled=True,enable_search=False).provider
    workshop=SessionWorkshop(provider,max_attempts=len(cases))
    with journal.open('x',encoding='utf-8') as log:
        def save(record):
            log.write(json.dumps(record,ensure_ascii=False)+'\n');log.flush();os.fsync(log.fileno())
        for number,prompt in enumerate(cases,1):
            save(dict(event='DISPATCH',case=number,prompt=prompt))
            try:
                result=workshop.generate(dict(prompt=prompt,request_id=f'probe-{number:04}'))
                save(dict(event='RESULT',case=number,result=result,telemetry=provider.telemetry[-1:]))
                print(f'Case {number}: generated {len(result["candidates"])} candidates in {result["generation"]["elapsed_ms"]/1000:.2f}s',flush=True)
            except ValueError as error:
                save(dict(event='ERROR',case=number,error=str(error),telemetry=provider.telemetry[-1:]))
                print(f'Case {number}: {error}',flush=True)
    print(f'{provider.calls} paid attempts. No audio or family records. No human quality ratings.',flush=True)


if __name__=='__main__':main()
