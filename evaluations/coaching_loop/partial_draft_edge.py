"""Isolate draft lead time with a real fast-card request, simulated endpoints and the Edge UI."""
import argparse
from contextlib import ExitStack, closing
import json
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from src.ede.guided_reasoner import GuidedReasoner
from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from tests.test_fast_live_worklist import Provider
from tests.test_guided_events import event


OPENING = 'It is the last bus. Should the driver wait for someone running to the stop?'
IDEA = 'I would wait at the stop. It is the last bus.'
REVISION = 'Actually, no. The driver needs to get home too.'


def run(output, *, paid=False, arms=('final_only','stable','reversal')):
    output.mkdir(exist_ok=False, parents=True)
    lock = Lock()
    calls = 0
    with sync_playwright() as tool, closing(tool.chromium.launch(channel='msedge', headless=True)) as browser:
        for arm in arms:
            reasoner = GuidedReasoner(allow_paid_api=True, max_calls=2, model='gpt-6.1-terra',
                                      fast_live=True, enable_search=False)
            real = reasoner.provider.request
            auxiliary = Provider()
            auxiliary.release.set()
            def request(packet, **options):
                nonlocal calls
                if options['task'] != 'LIVE_CARD' or not paid:
                    return auxiliary.request(packet, **options)
                with lock:
                    if calls >= 4:
                        raise ValueError('Paid cap reached')
                    calls += 1
                    with (output/'requests.jsonl').open('a', encoding='utf-8') as f:
                        print(json.dumps(dict(arm=arm, call=calls, status='reserved')), file=f)
                return real(packet, **options)
            reasoner.provider.request = request
            key = uuid4().hex
            with ExitStack() as stack:
                repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
                family = stack.enter_context(closing(FamilyService(repo, 'fictional', reasoner=reasoner)))
                family.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child', child_id='c'))
                family.companion = CompanionPilot(family, 'c')
                app = family.rehearsal
                server = stack.enter_context(create_server('127.0.0.1', 0, key, app))
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                stack.callback(thread.join, 3)
                stack.callback(server.shutdown)
                url = f'http://127.0.0.1:{server.server_port}'
                page = stack.enter_context(closing(browser.new_page()))
                page.goto(url + '/library#local-key=' + key)
                page.locator('[data-view="conversation"]').click()
                page.locator('#topic').fill(OPENING)
                with page.expect_response('**/start') as started:
                    page.get_by_role('button', name='Start text conversation', exact=True).click()
                sid = started.value.json()['session_id']
                expect(page.locator('#live-coach-root')).to_be_visible()
                api = tool.request.new_context(base_url=url, extra_http_headers={'X-Agora-Key':key})
                stack.callback(api.dispose)
                app.engine.controls(soniox_native_confidence_trial=True)
                def utter(role, words, onset, version=1, partial=False):
                    response = api.post('/events', data=event(sid, event_id=f'{role}-{version}',
                        event_type='TRANSCRIPT_PARTIAL' if partial else 'TRANSCRIPT_FINAL', turn_id=role,
                        speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT', text=words,
                        start_ms=onset, end_ms=app.now(), transcript_version=version, speaker_confidence=1))
                    assert response.ok, response.text()
                utter('PARENT', OPENING, max(0, app.now()-40))
                onset = app.now()
                utter('CHILD', IDEA, onset, partial=True)
                jobs = app.coaching_jobs
                target = app.engine.state.turns['CHILD']
                preparation = dict(ready=jobs.prepares_from_speech, fast=jobs.fast_live, slot=bool(jobs.cadence.slot),
                    job=bool(jobs.future), scope=bool(jobs.scope_probe), speaker=target['speaker'],
                    status=target['transcript_status'], controls=dict(app.engine.state.controls),
                    has_boundary=bool(app.engine.discussion_boundary), live_enabled=app.engine.reasoner.delivery_enabled)
                if arm != 'final_only':
                    with app.engine.lock:
                        jobs.prepare_from_speech(app.engine.state.turns['CHILD'], IDEA, app.now())
                page.wait_for_timeout(2500)
                before = len(app.engine.state.display_history)
                utter('CHILD', REVISION if arm=='reversal' else IDEA, onset, 2)
                for _ in range(120):
                    rendered = [r for r in app.engine.state.display_history if r.get('rendered_at_ms') is not None]
                    if rendered:
                        break
                    page.wait_for_timeout(100)
                visible = page.locator('#coaching').inner_text()
                cards = [dict(text=r['guidance']['message'], in_dom=r['guidance']['message'] in visible,
                        timing=r.get('delivery_timing'), kind=r.get('kind')) for r in rendered]
                row = dict(arm=arm, synthetic_lead_ms=2500, preparation=preparation, before_final=before, cards=cards,
                           started=jobs.partial_draft.started, reused=jobs.partial_draft.reused,
                           telemetry=reasoner.provider.telemetry)
                (output/(arm+'.json')).write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding='utf8')
                print(arm, before, row['started'], row['reused'], [(c['text'], c['timing']['final_to_display_ms']) for c in cards], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api', action='store_true')
    parser.add_argument('--arms',nargs='+',choices=('final_only','stable','reversal'),default=('final_only','stable','reversal'))
    parser.add_argument('--out', type=Path, required=True)
    args=parser.parse_args()
    run(args.out, paid=args.allow_paid_api, arms=args.arms)
