"""Timing-only comparison of fixed contributions on a causal stream of final turns.

The two arms share the candidate's original availability, wording, lane, source,
and end-of-life. The delayed arm withholds a new suggestion until the next
confirmed parent/child turn, for at most one 20-second coaching interval. This
is a comparison condition, not a learned timing policy.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import runpy

from . import returning_glance_book, returning_glance_inquiry, returning_glance_lunch


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'reports/returning-glance-20261126'
INTERVAL = 20_000
ARMS = ('AVAILABLE', 'NEXT_FINAL')


def timeline(case, arm):
    if arm not in ARMS:
        raise ValueError(arm)
    cards = {c['id']: c for c in case['cards']}
    if len(cards) != len(case['cards']):
        raise ValueError('Duplicate candidate ID')
    events = defaultdict(lambda: defaultdict(list))
    end = case['end_ms']
    for turn in case['turns']:
        events[turn['at_ms']]['turns'].append(turn)
    for card in cards.values():
        at = card['at_ms']
        events[at]['offers'].append(card)
        events[at + INTERVAL]['deadline'].append(card['id'])
        events[at + 30_000]['common_glance'].append(card['id'])
        if card.get('end_ms') is not None:
            events[card['end_ms']]['retire'].append(card['id'])
    events[end]
    live, pending, released, seen = {}, {}, {}, []
    frames = {}
    for tick in sorted(t for t in events if t <= end):
        event = events[tick]
        for turn in event['turns']:
            seen.append(turn)
        for key in event['retire']:
            live.pop(key, None)
            pending.pop(key, None)
        next_final = any(t['role'] in ('PARENT', 'CHILD') for t in event['turns'])
        for key in list(pending):
            if tick < end and (next_final or key in event['deadline']):
                live[key] = released[key] = tick
                del pending[key]
        for card in event['offers']:
            ids = {t['id'] for t in seen}
            if not set(card['evidence_ids']).issubset(ids):
                raise ValueError(f"Candidate cites a future or absent turn: {card['id']}")
            if tick >= end or (card.get('end_ms') is not None and tick >= card['end_ms']):
                continue
            if arm == 'AVAILABLE':
                live[card['id']] = released[card['id']] = tick
            else:
                pending[card['id']] = tick
        frames[tick] = (dict(live), len(seen))
    # Glances anchored both to original readiness and to each arm's own issue.
    # Inserting observation times cannot change the policy's decisions.
    extra = {t + d for t in released.values() for d in (10_000, 30_000) if t + d <= end}
    base = sorted(frames)
    for tick in extra.difference(frames):
        frames[tick] = frames[base[bisect_right(base, tick) - 1]]
    return dict(frames=frames, released=released)


PAINT = """async ({cards, turns, routes}) => {
 const mod = await import('/talking-point.mjs');
 const chosen = mod.inquiryCards(cards);
 const target = document.getElementById('coaching');
 mod.renderInquiryTracks(target, routes, chosen, turns, null, null, false);
 await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
 const result = {};
 for (const node of target.querySelectorAll('.talking-point[data-display-id]')) {
   const text = [...node.querySelectorAll('.talking-point-lead, .talking-point-detail')]
       .filter(n=>n.getClientRects().length).map(n=>n.textContent).join(' ').trim();
   const box=node.getBoundingClientRect();
   const full=box.width>0 && box.height>0 && box.left>=0 && box.top>=0 &&
       box.right<=innerWidth+0.5 && box.bottom<=innerHeight+0.5;
   result[node.dataset.displayId]={full,text};
 }
 return result;
}"""


def render_case(page, case, routes):
    cards = {c['id']: c for c in case['cards']}
    turns = sorted(case['turns'], key=lambda t:t['at_ms'])
    rows = []
    for arm in ARMS:
        simulation = timeline(case, arm)
        release = simulation['released']
        samples = {}
        prior = None
        for tick, (live, count) in sorted(simulation['frames'].items()):
            # Ordered live items and turn receipts are the only browser inputs.
            # Never send a future turn, even on an accelerated replay.
            state = (tuple(live.items()), count)
            if prior != state:
                active = [dict(display_id=key, issued_at_ms=cards[key]['at_ms'], route_kind=cards[key].get('route_kind'),
                    guidance=dict(message=cards[key]['text'], evidence_turn_ids=cards[key]['evidence_ids']))
                    for key, at in live.items()]
                evidence = [dict(turn_id=t['id'], speaker=t['role'], text=t['text'], transcript_status='FINAL')
                            for t in turns[:count]]
                visible = page.evaluate(PAINT, dict(cards=active, turns=evidence, routes=routes))
                prior = state
            samples[tick] = visible
        observed_ticks = sorted(samples)
        def sample(key, tick):
            if tick is None or tick > case['end_ms']:
                return 'CENSORED'
            index = bisect_right(observed_ticks, tick)-1
            node = samples[observed_ticks[index]].get(key) if index >= 0 else None
            if not node:
                return 'ABSENT'
            if ' '.join(node['text'].split()) != ' '.join(cards[key]['text'].split()):
                return 'FOLDED'
            return 'FULL' if node['full'] else 'CLIPPED'
        for key, card in cards.items():
            at = release.get(key)
            first = next((t for t in observed_ticks if key in samples[t]), None)
            origin = case.get('candidate_origin', 'ARCHIVED_REAL_MODEL')
            rows.append(dict(case=case['id'], id=key, arm=arm, origin=origin,
                offered_ms=card['at_ms'], issued_ms=at, first_visible_ms=first,
                glance_ms=card['at_ms']+30_000, status=sample(key, card['at_ms']+30_000),
                first_plus30=(sample(key, first+30_000) if first is not None else
                              'NEVER_RENDERED' if card['at_ms'] < case['end_ms'] else 'CENSORED'),
                own_plus30=sample(key, at+30_000 if at is not None else None),
                own_plus10=sample(key, at+10_000 if at is not None else None),
                human_usefulness=None, parent_use=None))
    return rows


def run_edge(cases):
    from playwright.sync_api import sync_playwright, expect
    from tests.test_soniox_live import Socket
    pilot = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))
    rows = []
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        for case in cases:
            if not case['cards']:
                continue
            with pilot['family_window'](pw, Path(temp)/(case['id']+'.db')) as (page, family, _, _):
                family.rehearsal.reasoner.delivery_interval_ms = INTERVAL
                family.rehearsal.transcribe.connector = lambda *args, **kwargs: Socket()
                page.set_viewport_size({'width':1440, 'height':810})
                page.locator('#parent-name').fill('Parent')
                page.locator('#child-name').fill('Child')
                page.locator('#consent').check()
                page.locator('#setup button').click()
                expect(page.locator('.agora-review-link').first).to_be_visible()
                child = family.companion.child_id
                choice = family.rehearsal.session_starters.use_topic(dict(prompt=case['title']),child_id=child)
                plan = family.plans.save(dict(child_id=child, starter=dict(id=choice['item']['id'])))['plan']
                page.reload()
                page.locator('.agora-saved-plans').get_by_role('button', name=plan['title']).click()
                page.locator('.agora-plan-actions button').last.click()
                page.locator('#recording-assent').check()
                page.locator('#recording-coach').check()
                with patch('src.coaching_jobs.CoachingJobs.pump', lambda *_:None):
                    page.locator('#start-recording').click()
                    expect(page.locator('.inquiry-track')).to_have_count(2)
                    # Freeze server polling; the comparison feeds identical admitted
                    # words to the production renderer in this real mounted session.
                    held_polls = []
                    page.route('**/session/view*', lambda request: held_polls.append(request))
                    page.wait_for_timeout(650)
                    from src.ede.inquiry_routes import visible_routes
                    routes = visible_routes(family.rehearsal.engine.state)
                    try:
                        rows.extend(render_case(page, case, routes))
                    finally:
                        page.unroute('**/session/view*')
                        for request in held_polls:
                            request.continue_()
    return rows


def merged_cases(fresh=None):
    cases = [returning_glance_lunch.load_case(), returning_glance_inquiry.load_case(), returning_glance_book.load_case()]
    if fresh is not None:
        data = json.loads(Path(fresh).read_text(encoding='utf-8'))
        originals = {c['id']: c for c in cases}
        for tested in data['cases']:
            source = originals[tested['id']]
            if tested['cards']:
                case = dict(source, id=source['id']+'-fresh',
                            candidate_origin='FRESH_MODEL_CHECKPOINT', cards=deepcopy(tested['cards']))
                cases.append(case)
        continuous = Path(fresh).with_name('book-continuous.json')
        if continuous.exists():
            run = json.loads(continuous.read_text(encoding='utf-8'))
            if run['mode'] == 'FRESH_MODEL_EDGE' and not run['cards']:
                source = originals['book']
                times = {t['id']:t['at_ms'] for t in run['actual_finals']}
                turns = [dict(t, at_ms=times[t['id']]) for t in source['turns']]
                cases.append(dict(source, id='book-stream', candidate_origin='FRESH_CONTINUOUS',
                                  turns=turns, end_ms=turns[-1]['at_ms'], cards=[]))
    return cases


def run(out, fresh):
    out.mkdir(parents=True, exist_ok=True)
    cases = merged_cases(fresh)
    rows = run_edge(cases)
    counts = {c['id']: {arm: dict(Counter(r['status'] for r in rows if r['case'] == c['id'] and r['arm'] == arm))
                        for arm in ARMS} for c in cases}
    result = dict(design='fixed wording; immediate availability vs one more final or at most 20s',
        viewport=[1440,810], clock='accelerated source/estimated replay clock, measured DOM geometry after two animation frames',
        glances='primary: same readiness+30s in both arms; secondary: issue+10/30s',
        limitations=['Archived cards lacking lane metadata use the shipping QUESTION fallback.',
                     'Historical retirements are frozen in both arms. Timing cannot change the fixed human conversation.',
                     'Fresh independent checkpoints lack a continuous subsequent model lifecycle. Their +30 measurements are renderer projections.',
                     'A readable card is not evidence of a parent reading it or of educational benefit.'],
        rows=rows, counts=counts, human_ratings=None)
    (out/'comparison.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    from .returning_glance_review import write_review
    write_review(out, cases, result)
    print(json.dumps(counts))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--fresh', type=Path)
    args=parser.parse_args()
    run(args.out, args.fresh)
