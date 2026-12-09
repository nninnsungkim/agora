"""Blind, fixed-input comparison. No service call without an explicit flag."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
from time import perf_counter

from src.ede.reasoner import OpenAIReasoner
from src.session_library import prepare_library
from src.session_starters import FULL_PLAN_PROMPT, PROMPT, SessionWorkshop


CASES = (
    ('ticket', 'en', 'We have a ticket printed with two times. Could both be right? I want to figure it out together.', None),
    ('unknown-book', 'ko', '우리가 만든 책 «은종이 모자»에서 주인공이 모자를 동생에게 건넨 데까지 읽었어. 그 장면을 이야기하고 싶어.', None),
    ('edit', 'en', 'Shorten only what I say first. Keep the rest of this plan.', 'AG037'),
    ('purpose', 'ko', '규칙을 정하기보다는 학교에서 아이가 실제로 겪은 일을 듣고 싶어.', 'AG053-ko'),
)
ARMS = (('A','gpt-6.1-terra'), ('B','gpt-6.1-terra'), ('C','gpt-6-astra'))


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')


def run_case(task):
    case, arm, model, folder = task
    name, language, request, prior = case
    prefix = folder / (name + '-' + arm)
    # Exclusive reservation before dispatch, including timeouts or interruption.
    marker = prefix.with_suffix('.reserved')
    with marker.open('x', encoding='utf-8') as out:
        out.write(model)
    provider = OpenAIReasoner(allow_paid_api=True, model=model, max_calls=1)
    provider.timeout = 90
    actual = provider.request
    record = dict(case=name, arm=arm, model=model, language=language, request=request)

    def compare(packet, **options):
        # Isolate the planning task from evidence, schema, language, and token ceiling.
        # An edit uses the legacy revision prompt in both arms; the difference is
        # the instruction to preserve or rethink the complete plan.
        if arm == 'A':
            current = FULL_PLAN_PROMPT.read_text(encoding='utf-8')
            options['prompt'] = options['prompt'].replace(current, PROMPT.read_text(encoding='utf-8')).replace(
                'This request is for one complete plan. In reading_ids select only supplied '
                'sources this plan actually needs; an empty list is fine. For a revision '
                'limited to the first spoken words choose OPENING_ONLY. For a change in '
                'purpose, reconsider the exploration, ending and sources together.',
                'This request is for one complete plan. Always include one concrete educational opportunity, '
                'a usable exploration and a way to finish.')
        record.update(packet=deepcopy(packet), instructions=options['prompt'], schema=options['output_schema'],
                      effort=options['reasoning_effort'], max_output_tokens=options['max_output_tokens'])
        raw = actual(packet, **options)
        record['raw'] = raw
        return raw

    provider.request = compare
    start = perf_counter()
    try:
        previous = dict(id=prior, **prepare_library(prior)) if prior else None
        result = SessionWorkshop(provider).generate(dict(prompt=request,request_id='comparison-'+name),
                targeted_edit=bool(prior), previous_invitation=previous, language=language, require_guide=True)
        record['brief'] = result['candidates'][0]['brief']
    except (ValueError, RuntimeError, KeyError) as exc:
        record['error'] = str(exc)
    record.update(seconds=round(perf_counter()-start, 3), calls=provider.calls,
                  telemetry=[{k:r[k] for k in ('usage','model','status','estimated_cost_usd','error') if k in r}
                             for r in provider.telemetry])
    write(prefix.with_suffix('.json'), record)
    return name, arm, provider.calls, 'brief' in record


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('--allow-paid', action='store_true')
    args = cli.parse_args()
    if not args.allow_paid or not os.environ.get('OPENAI_API_KEY'):
        cli.error('The comparison requires cost approval and a configured provider.')
    args.out.mkdir(exist_ok=True, parents=True)
    jobs = [(case, arm, model, args.out) for case in CASES for arm, model in ARMS]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(run_case, jobs):
            print(*result, flush=True)
