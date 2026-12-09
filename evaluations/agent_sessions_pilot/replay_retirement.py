"""Matched Edge replay of archived A/C finals and coaching judgments.

Work is released at the archived checkpoints on a logical clock. The archived
scope failure is injected at the pre-commit boundary. The product parser,
Engine, Governor, HTTP projection, Edge paint and browser ACK all run locally.
"""
from argparse import ArgumentParser
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / 'reports' / 'agent-sessions-20261125'


def archived_work(data):
    calls = [call for call in data['product_calls']
             if call['status'] == 'RETURNED' and call['task'] == 'COACHING']
    decisions = [decision for decision in data['end_snapshot']['decisions']
                 if decision['reason_codes'] != ['CALL_BUDGET_EXHAUSTED']]
    assert len(calls) == len(decisions)
    for call, decision in zip(calls, decisions, strict=True):
        timing = decision['work_timing']
        yield (timing['work_started_at_ms'], 'prepare', (call['output'], timing['basis_turn_id']))
        yield (decision['decided_at_ms'], 'commit', decision.get('error'))


def run(pw, case, output):
    from playwright.sync_api import expect
    from src.ede.guided_reasoner import GuidedReasoner
    from src.ede.reasoner import ProviderError
    from src.family.companion import CompanionPilot
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.iphone_experiment import create_server

    code = case[0]
    archive = ARCHIVE / code / 'evidence.json'
    data = json.loads(archive.read_text(encoding='utf-8-sig'))
    archived_turns = data['end_snapshot']['turns']
    turns = [(log['receipt']['session_ms'], 'say', archived_turns[log['receipt']['turn_id']])
             for log in data['turns']]
    steps = sorted(turns + list(archived_work(data)), key=lambda step: step[0])
    preparation = next(call['unix_ms'] - data['start_unix_ms'] for call in data['product_calls']
                       if call['task'] == 'PRESESSION_PREPARATION' and call['n'] == 3
                       and call['status'] == 'RETURNED')
    if case == 'C-control':
        steps = sorted((30000 if at == 33079 and event == 'commit' else at, event, payload)
                       for at, event, payload in steps)
    reasoner = GuidedReasoner(allow_paid_api=True, max_calls=1, enable_search=False,
                              context_enabled=True, model='gpt-6.1-terra', reasoning_effort='low')
    # Every provider call must match an explicitly supplied archived judgment.
    reason = {}
    seen = []

    def reply(packet, *, task, output_schema, **options):
        if task != 'COACHING' or not reason:
            raise ProviderError('REPLAY_HAS_NO_MATCHING_PROVIDER_RESPONSE')
        assert reason['basis'] == packet['latest_turn_id']
        raw = json.loads(json.dumps(reason['output']).replace(data['end_snapshot']['session_id']+'_d',
                                                                packet['session_id']+'_d'))
        raw['state_version'] = packet['state_version']
        if 'prepared_investigation_id' not in output_schema['properties']:
            assert raw.pop('prepared_investigation_id', None) is None
        seen.append(dict(at_ms=clock[0], basis=reason['basis']))
        return raw

    reasoner.provider.request = reply
    key = uuid4().hex
    events = []
    with closing(Repository('sqlite:///:memory:', initialize=True)) as repo, closing(
            FamilyService(repo, f'replay-{case}', reasoner=reasoner)) as family:
        family.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child',
                            child_id='replay-child'))
        family.companion = CompanionPilot(family, 'replay-child')
        app = family.rehearsal
        clock = [0]
        app.now = lambda: clock[0]
        with create_server('127.0.0.1', 0, key, app) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = pw.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport=dict(width=1280, height=800))
            page.set_default_timeout(6000)
            errors = []
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            sid = None
            try:
                url = f'http://127.0.0.1:{server.server_port}'
                # This replay supplies the archived plan itself. Use the
                # text-only QA entry without entering the product's plan editor.
                page.goto(url + '/library#local-key=' + key)
                page.locator('[data-view="conversation"]').click()
                page.locator('#topic').fill(data['plan']['title'])
                with page.expect_response('**/start') as start:
                    page.get_by_role('button', name='Start text conversation', exact=True).click()
                start_data = start.value.json()
                sid = start_data['session_id']
                engine = app.engine
                jobs = app.coaching_jobs
                engine.state.session_brief = deepcopy(data['started_plan'])
                # Use archived start/completion times in place of network/work
                # scheduling. State changes, painting and ACKs remain real.
                jobs.pump = lambda now: None
                api = pw.request.new_context(base_url=url, extra_http_headers={'X-Agora-Key':key})
                expect(page.locator('#live-coach-root')).to_be_visible()
                cards = page.locator('#coaching .talking-point-lead')
                question = page.locator('#live-coach-root').get_by_text('Open question', exact=False)
                steps.sort(key=lambda item: item[0])
                candidate = None

                def frame(label):
                    # Wait for the next actual view response before sampling.
                    page.wait_for_event('response', predicate=lambda response:
                        response.url.endswith('/session/view') and response.ok)
                    page.locator('#live').evaluate(
                        '() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
                    shot = output / f'{case}-{label}.png'
                    page.screenshot(path=str(shot))
                    vis = [p.inner_text() for p in question.all() if p.is_visible()]
                    return dict(label=label, at_ms=clock[0], picture=shot.name,
                                cards=cards.all_inner_texts(), visible_open_question=vis,
                                phase=app.phase,
                                conversation=page.locator('#live-coach-root').inner_text())

                for at, event, payload in steps:
                    clock[0] = at
                    if event == 'say':
                        turn = payload
                        response = api.post('/events', data=dict(schema_version='guided.turn.v1',
                            session_id=sid, event_id='replay-'+turn['turn_id'], event_type='TRANSCRIPT_FINAL',
                            turn_id=turn['turn_id'], transcript_version=1, speaker=turn['speaker'],
                            speaker_id=turn['speaker_id'], role_source=turn['role_source'], text=turn['text'],
                            start_ms=turn['start_ms'], end_ms=turn['end_ms'],
                            source=turn['source'], input_kind='SYNTHETIC_TEXT', timing_source='SYNTHETIC',
                            asr_confidence=1, speaker_confidence=None, overlap_ms=None, word_timings=[]))
                        assert response.ok, response.text()
                        entry = response.json()['turn']
                        assert all(entry[field] == turn[field] for field in ('text','speaker','start_ms','end_ms'))
                        events.append(dict(event='turn', at_ms=at, turn_id=turn['turn_id'],
                                           role=turn['speaker'], text=turn['text']))
                        if code == 'C' and len([e for e in events if e['event']=='turn']) == 6:
                            events.append(dict(event='frame', **frame('01-game-stop')))
                    elif event == 'prepare':
                        raw, basis = payload
                        if at >= preparation:
                            engine.state.session_brief = deepcopy(data['end_snapshot']['plan'])
                        reason.update(output=deepcopy(raw), basis=basis)
                        if case == 'C-control' and at == 28304:
                            reason['output']['guidance'] = dict(
                                message='How could the fox sneak past without being heard?',
                                evidence_turn_ids=[basis], confidence='HIGH', reported_words=None)
                            reason['output']['learning_update'] = dict(review=None,
                                plan=dict(opportunity='Kit proposed sneaking around the slide.',
                                          intended_child_action='Choose a quieter way for the fox to get past.',
                                          evidence_turn_ids=[basis]))
                            # Same archived input and later judgments; this one
                            # authored point exists solely to test card removal.
                        snap = engine.state.snapshot(at)
                        assert basis == snap['latest_turn']['turn_id'], (at, basis, snap['latest_turn'])
                        jobs.cadence.observe(snap['latest_turn'], snap['controls'], at)
                        snap['delivery_policy'] = jobs.cadence.policy()
                        if engine.discussion_boundary:
                            snap['discussion_boundary'] = deepcopy(engine.discussion_boundary)
                        candidate = engine.prepare_snapshot(snap)
                        assert not candidate['error'], (at, candidate['error'], candidate['validation_error'])
                    else:
                        if payload:
                            candidate['error'] = payload
                        result = engine.commit(candidate, at)
                        jobs.cadence.finish(result, at)
                        events.append(dict(event='decision', at_ms=at, decision=result['decision'],
                                           reasons=result['reason_codes'],
                                           display_id=result.get('display_id'), source='archived_output'))
                        if result.get('issued'):
                            lead = result['guidance']['message'].split('\n\n')[0]
                            expect(cards.get_by_text(lead, exact=True)).to_be_visible()
                            # Browser ACK must be recorded before leaving the
                            # controlled receipt time.
                            for _ in range(40):
                                if any(row.get('rendered_at_ms') is not None and
                                       row['display_id'] == result['display_id'] for row in engine.state.display_history):
                                    break
                                page.wait_for_timeout(25)
                            else:
                                raise AssertionError('No browser ACK for '+lead)
                        if code == 'A' and at == 41262:
                            events.append(dict(event='frame', **frame('01-two-points')))
                        if code == 'A' and payload == 'DISCUSSION_SCOPE_UNCONFIRMED':
                            events.append(dict(event='frame', **frame('02-scope-unconfirmed')))
                        if code == 'C' and at == (30000 if case == 'C-control' else 28302):
                            events.append(dict(event='frame', **frame('00-before-stop')))
                clock[0] = data['end_snapshot']['session_ms']
                ending = frame('03-before-end')
                events.append(dict(event='frame', **ending))
                before = page.locator('#end').evaluate('''button => {
                    const css = getComputedStyle(button);
                    const text = document.createRange();
                    text.selectNodeContents(button);
                    return {text:button.textContent, color:css.color, background:css.backgroundColor,
                            width:text.getBoundingClientRect().width};
                }''')
                with page.expect_response('**/control') as end:
                    page.locator('#end').click()
                assert end.value.json()['ended'] and app.phase == 'ended'
                stored = repo.session(family.family_id, sid)
                assert stored['status'] == 'ENDED'
                assert not errors, errors
                return dict(case=case, archive_sha256=sha256(archive.read_bytes()).hexdigest(),
                            exact_input_count=len(turns), provider_calls=seen, events=events,
                            end_control=before, stored_state=stored['status'],
                            presentation_events=engine.state.presentation_events,
                            display_history=engine.state.display_history, paid_calls=0)
            finally:
                browser.close()
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--product', type=Path, default=ROOT)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--case', choices=('A','C','C-control'), required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    sys.path[:0] = [str(args.product.resolve()), str(ROOT/'.local'/'web-python'),
                    str(ROOT/'.local'/'family-python')]
    os.environ['OPENAI_API_KEY'] = 'OFFLINE_REPLAY'
    with patch('urllib.request.urlopen', side_effect=AssertionError('Network disabled in replay')):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as browser_api:
            result = run(browser_api, args.case, args.out)
    (args.out/f'{args.case}.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
