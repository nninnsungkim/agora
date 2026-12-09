"""Paired fast-card generation on fictional scripted prefixes. No participant data or audio."""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
import re
from time import perf_counter
from types import ModuleType

from src.ede import fast_card
from src.ede.contracts import arr, obj
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from tests.test_guided_events import event


BASE = '28b59fe'
MAIN = 'gpt-6.1-terra'
ARMS = [('previous-low', MAIN, 'low'), ('current-low', MAIN, 'low'),
        ('current-none', MAIN, 'none'), ('small-none', 'gpt-5.4-mini', 'none')]
SCRIPTS = {
    'en': ['Should the last bus wait for a runner?', "I'd wait. It's the last one.",
           'Even if the driver has to go?', "Oh. The driver could have a bus to catch too.",
           'So where does that leave your rule?', "Hang on, maybe it's who gets stranded. How would you tell?"],
    'ko': ['축제에 쓸 큰 천이 한 장 남았어. 어디에 쓸까?', '난 입구에 달래. 다들 보잖아.',
           '비 오는 날에도?', '그러네. 유모차 있는 데는 비 맞겠다. 반 접어서 둘 다 가리면?',
           '반으로 접으면 어디까지 닿지?', '모르겠어. 여기서 넓이를 어떻게 재지?'],
}
OPENING_SEQUENCE = {'en':[
    "One table at the school fair is empty. What would you put there?", "I'd put a game there. Everyone likes games.",
    "What kind?", "A mystery bag. You reach in and guess what's inside.",
    "Your cousin won't put her hand in a bag she can't see into.", "Oh. She could shake it instead. Same game, different clue.",
    "I'm playing. It rattles. I say it's a key.", "It could be anything metal. I want one more clue before you guess.",
    "All right. Which clue?", "Maybe let you ask a yes-or-no question. But you could just ask, is it a key?",
]}


def line(path, record):
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(record, ensure_ascii=False) + '\n')
        f.flush()


def summarize(out):
    from src.ede.usage_cost import estimate
    def records(name):
        return [json.loads(l) for l in (out/name).read_text(encoding='utf8').splitlines()]
    cards = records('cards.jsonl')
    logs = [r['record'] for r in records('requests.jsonl') if 'record' in r]
    calls = [r for r in logs if r['task']=='LIVE_CARD']
    if len(calls) != len(cards):
        raise ValueError('Missing provider record for a card; reconcile before attributing costs')
    for row, call in zip(cards,calls):
        row['estimated_text_usd'] = estimate(call, MAIN)['estimated_cost_usd']
    scores=json.loads((out/'uncalibrated-scores.json').read_text(encoding='utf8'))
    summary = {}
    for name, _, _ in ARMS:
        rows = [r for r in cards if r['arm']==name]
        if not rows:
            continue
        windows = repeats = 0
        for lang in SCRIPTS:
            openings = [re.findall(r'\w+', r['message'].casefold())[:2] for r in rows
                        if r['language']==lang and r.get('message')]
            triplets = list(zip(openings, openings[1:], openings[2:]))
            windows += len(triplets)
            repeats += sum(a==b==c for a,b,c in triplets)
        costs = [r['estimated_text_usd'] for r in rows]
        ratings = [r['score'] for r in scores if r['arm']==name]
        summary[name] = dict(attempts=len(rows), returned_cards=sum(bool(r.get('message')) for r in rows),
            median_generation_ms=median(r['generation_ms'] for r in rows),
            kinds=dict(Counter(r['kind'] for r in rows if r.get('kind'))),
            eligible_three_card_windows=windows, identical_two_word_openers_three_times=repeats,
            uncalibrated_score_sum=sum(ratings), maximum_score=2*len(ratings),
            estimated_text_usd=sum(costs) if None not in costs else None)
    all_costs = [estimate(r, MAIN)['estimated_cost_usd'] for r in logs]
    report = dict(arms=summary, requests=len(logs), estimated_total_usd=sum(all_costs) if None not in all_costs else None)
    (out/'summary.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print(json.dumps(report,indent=2))


def run(out, opening_sequence=False):
    out.mkdir(parents=True, exist_ok=True)
    ledger = out / 'requests.jsonl'
    if ledger.exists():
        raise ValueError('Select a fresh output directory; previous calls are not replayed.')
    module = ModuleType('src.ede.archived_fast_card')
    module.__package__ = 'src.ede'
    code = subprocess.check_output(['git', 'show', BASE + ':src/ede/fast_card.py'])
    exec(compile(code, 'archived_fast_card.py', 'exec'), module.__dict__)
    scripts = OPENING_SEQUENCE if opening_sequence else SCRIPTS
    study_arms = ARMS[:2] if opening_sequence else ARMS
    limit = 12 if opening_sequence else 28
    live = GuidedReasoner(allow_paid_api=True, model=MAIN, max_calls=limit, enable_search=False,
                          fast_live=True, reasoning_effort='low')
    real = live.provider.request
    rows = []
    requests = 0
    def reserve(packet, **kwargs):
        nonlocal requests
        if requests >= limit:
            raise RuntimeError('Comparison budget exhausted')
        requests += 1
        line(ledger, dict(n=requests, task=kwargs['task'], model=kwargs.get('model', MAIN),
                          effort=kwargs.get('reasoning_effort'), status='reserved'))
        try:
            reply = real(packet, **kwargs)
            if kwargs['task']=='LIVE_CARD':
                line(out/'raw-card-responses.jsonl', dict(n=requests, response=reply))
            return reply
        finally:
            telemetry = live.provider.telemetry[-1] if live.provider.telemetry else {}
            line(ledger, dict(n=requests, record=telemetry))
    live.provider.request = reserve
    for lang, script in scripts.items():
        offered = {key: [] for key, _, _ in study_arms}
        state = ConversationState(lang, topic=script[0], language=lang, child_age=9)
        state.stack_enabled = True
        state.controls['consent_active'] = True
        state.session_brief = dict(opening=script[0])
        for i, sentence in enumerate(script):
            role = 'PARENT' if i % 2 == 0 else 'CHILD'
            state.append(event(lang, event_id=f'e{i}', turn_id=f't{i}', event_type='TRANSCRIPT_FINAL',
                speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT',
                start_ms=i*8000, end_ms=i*8000+2200, text=sentence))
            if role != 'CHILD':
                continue
            snap = state.snapshot(i*8000+2300)
            if i == 3:
                # The third decision can use this completed, validated prior note; neither
                # it nor any output is shown to the other participant in these fixed scripts.
                worker = live.for_overlapping_generation()
                try:
                    worker.reason(dict(snap, live_ledger=True))
                    if worker.inquiry_update:
                        state.interaction_context = {**worker.inquiry_update,
                            'based_on_state_version':state.version, 'reviewed_through_turn_id':f't{i}'}
                except Exception as exc:
                    line(out/'ledger-notes.jsonl', dict(lang=lang, error=str(exc)))
                line(out/'ledger-notes.jsonl', dict(lang=lang, note=state.interaction_context))
            rotate = (i//2)%len(study_arms)
            arms = study_arms[rotate:] + study_arms[:rotate]
            for name, model, effort in arms:
                view = live.for_overlapping_generation()
                view.fast_reasoning_effort, view.fast_model = effort, model
                begin = perf_counter()
                row = dict(language=lang, turn=i+1, arm=name, prior=script[:i+1])
                try:
                    fixed = deepcopy(snap)
                    fixed['display_history'] = deepcopy(offered[name])
                    fixed['guidance_stack'] = deepcopy(offered[name][-2:])
                    response, kind = (module if name == 'previous-low' else fast_card).generate(view, fixed)
                    row.update(message=(response.get('guidance') or {}).get('message'), kind=kind)
                    if row['message']:
                        offered[name].append(dict(display_id=f'test{i}', guidance=response['guidance'],
                            kind=kind, practice=getattr(view,'card_practice',None), rendered_at_ms=fixed['now_ms']))
                except Exception as exc:
                    row['error'] = str(exc)
                row['generation_ms'] = round((perf_counter()-begin)*1000)
                rows.append(row)
                line(out/'cards.jsonl', row)
    scores = []
    for lang in scripts:
        cases = [r for r in rows if r['language']==lang and 'error' not in r]
        cases.sort(key=lambda r: sha256((str(r['turn'])+r['arm']+lang).encode()).digest())
        try:
            result = reserve(dict(state_version=1, cases=[dict(id=j, conversation=r['prior'],
                suggestion=r['message']) for j,r in enumerate(cases)]), task='EVAL_BLIND',
                prompt='Rate each suggestion against its conversation as known at that moment. 0 for recap, wrong or inappropriate intervention; 1 for relevant but modest help; 2 for a concrete new useful move or well-timed silence when the child is doing the work. Leave decisions with the child. Score silence zero when help would unblock the inquiry. Return all ids exactly once.',
                output_schema=obj(scores=arr(obj(id=dict(type='integer'),score=dict(type='integer',enum=[0,1,2])))),
                max_output_tokens=1300, reasoning_effort='low')
            rated = result['scores']
            if sorted(r['id'] for r in rated) != list(range(len(cases))):
                raise ValueError('Judge returned incomplete or duplicate IDs')
            for r in rated:
                case=cases[r['id']]
                scores.append(dict(language=lang, turn=case['turn'], arm=case['arm'], score=r['score']))
        except Exception as exc:
            line(out/'judge-errors.jsonl', dict(language=lang,error=str(exc)))
    (out/'uncalibrated-scores.json').write_text(json.dumps(scores,indent=2), encoding='utf-8')
    for name, _, _ in ARMS:
        arm=[r for r in rows if r['arm']==name and 'error' not in r]
        grades=[r['score'] for r in scores if r['arm']==name]
        print(name, len(arm), Counter(r['kind'] for r in arm),
              median(r['generation_ms'] for r in arm) if arm else None, grades)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--opening-sequence', action='store_true')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--allow-paid-api', action='store_true')
    mode.add_argument('--summarize', action='store_true')
    args = parser.parse_args()
    if args.allow_paid_api:
        run(args.out, args.opening_sequence)
    summarize(args.out)
