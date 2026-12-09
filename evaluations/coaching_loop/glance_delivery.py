"""Offline Edge delivery checks using archived wording and authored decisions.

No model or ASR requests. This is a UI/lifecycle fixture, not a quality replay.
"""
import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from src.ede.contracts import empty_attentive_guidance
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server


class AuthoredCoach:
    mode = 'REAL_LLM'  # Exercise the existing provider UI; transport is a fixture.
    contract = 'guidance.v1.5'
    durable_guidance = reference_delivery = replacement_enabled = True

    def __init__(self):
        self.message = None
        self.relation = None
        self.guidance_change = None
        self.calls = 0

    def reason(self, snapshot):
        self.calls += 1
        self.guidance_change = None
        output = empty_attentive_guidance(snapshot)
        if self.message:
            tid = snapshot['latest_turn']['turn_id']
            output['guidance'] = dict(message=self.message, evidence_turn_ids=[tid], confidence='HIGH')
            output['learning_update'] = dict(plan=dict(
                opportunity='Authored delivery fixture, not an educational judgment.',
                intended_child_action='Consider the offered comparison.', evidence_turn_ids=[tid]), review=None)
            if self.relation:
                output['retire_display_id'] = snapshot['active_guidance']['display_id']
                self.guidance_change = dict(relation=self.relation, evidence_turn_ids=[tid],
                    contribution='Authored replacement for comparison UI checks.',
                    advantage='Fixture-only authorization; no claim of greater insight.')
        return output


def run(out):
    from playwright.sync_api import sync_playwright
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    base = Path('reports/session-preparation-20261121')
    read = lambda p: json.loads(p.read_text(encoding='utf-8'))
    old = read(base/'tree-origins/audit.json')['runs'][0]['delivery_metrics'][0]['message']
    new = read(base/'preview-tree-origins/audit.json')['runs'][0]['delivery_metrics'][0]['message']
    protocol = read(base/'preview-cases/tree-origins-parent-child.json')
    source = protocol['source_turns']
    coach = AuthoredCoach()
    audit = dict(mode='AUTHORED_LIFECYCLE_ARCHIVED_WORDING_NOT_NEW_MODEL', paid_requests=0,
                 audio=False, quality_measured=False, cadence_measured=False,
                 transcript_source=protocol['source'], screenshots=[], checks={}, browser_errors=[])
    with closing(Repository('sqlite:///:memory:', initialize=True)) as repo:
        service = FamilyService(repo, 'glance-fixture', reasoner=coach)
        service.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child'))
        app = service.rehearsal
        key = uuid4().hex
        with create_server('127.0.0.1', 0, key, app) as server, sync_playwright() as p:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = p.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1050})
            page.on('pageerror', lambda e: audit['browser_errors'].append(str(e)))
            try:
                page.goto(f'http://127.0.0.1:{server.server_port}/library#local-key={key}')
                page.get_by_role('button', name='Start a conversation', exact=True).click()
                page.locator('#topic').fill(protocol['topic'])
                # The fixture controls lifecycle decisions, not scheduler timing.
                with patch('src.iphone_experiment.CoachingJobs', return_value=None):
                    page.get_by_role('button', name='Start text conversation', exact=True).click()
                    page.locator('#live').wait_for(state='visible')
                engine = app.engine
                clock = [10000]
                app.now = lambda: clock[0]
                # Apply the shipped Windows theme without changing the entry flow.
                page.evaluate("""() => {
                    document.body.classList.add('companion-app');
                    const css=document.createElement('link');css.rel='stylesheet';
                    css.href='/companion.css';document.head.append(css);
                }""")

                def push(index, partial=False):
                    turn = source[index]
                    role = protocol['role_mapping'][turn['role']]
                    engine.push(dict(turn_id=f't{index+1}', speaker=role,
                        speaker_id=turn['role'].lower(), text=turn['text'],
                        start_ms=turn['start_ms'], end_ms=turn['end_ms'],
                        event_type='TRANSCRIPT_PARTIAL' if partial else 'TRANSCRIPT_FINAL',
                        asr_confidence=1, speaker_confidence=1,
                        source='AUTHORED_UI_FIXTURE_PUBLISHED_TEXT', input_kind='SYNTHETIC_TEXT'))

                def capture(name):
                    path = out/(name+'.png')
                    page.screenshot(path=str(path), full_page=True)
                    audit['screenshots'].append(str(path))
                    audit.setdefault('views', {})[name] = app.view(engine.state.session_id,
                        include_turns=True, include_diagnostics=False)

                for i in range(3):
                    push(i)
                coach.message = old
                first = engine.decide(clock[0])
                assert first.get('issued'), first
                page.wait_for_function('text => document.querySelector("#coaching [data-guidance-message]")?.dataset.guidanceMessage === text', arg=old)
                page.wait_for_function('() => !document.querySelector("#coaching .talking-point-context").hidden')
                page.locator('.talking-point-evidence').evaluate('(node) => node.open=true')
                page.evaluate('window.originalPoint=document.querySelector("#coaching [data-guidance-message]")')
                # Browser ACK must precede replacement; visibility is not reading.
                page.wait_for_timeout(1100)
                assert engine.state.display_history[0].get('rendered_at_ms') is not None
                capture('01-current')

                for i in range(3,5):
                    clock[0] = max(clock[0]+1000, source[i]['end_ms']+100)
                    push(i, partial=True)
                    page.wait_for_timeout(80)
                    push(i)
                coach.message = None
                engine.decide(clock[0])
                page.wait_for_timeout(1100)
                audit['checks']['same_point_node_survives_followups_and_wait'] = page.evaluate(
                    'window.originalPoint === document.querySelector("#coaching [data-guidance-message]")')
                audit['checks']['open_evidence_survives_refresh'] = page.locator('.talking-point-evidence').evaluate('(n)=>n.open')
                audit['checks']['retention_is_not_new_exposure'] = len(engine.state.display_history)==1
                capture('02-held-after-followups')

                clock[0] += 21000
                push(5)
                coach.message, coach.relation = new, 'EXTENDS'
                replacement = engine.decide(clock[0])
                assert replacement.get('issued'), replacement
                page.wait_for_function('text => document.querySelector("#coaching [data-guidance-message]")?.dataset.guidanceMessage === text', arg=new)
                page.wait_for_function('() => document.querySelector("#coaching-history summary").textContent === "What changed"')
                page.locator('#coaching-history > summary').click()
                page.wait_for_function('text => document.querySelector("#coaching-history-cards")?.textContent.includes(text)', arg=old)
                audit['checks']['previous_is_exact_and_historical'] = page.locator('#coaching-history-cards').inner_text().endswith(old)
                assert app.view(engine.state.session_id, include_turns=True)['guidance_glance']['previous_display_id']==first['display_id']
                capture('03-replacement-and-previous')

                # Existing retirement command, not an authored claim about scope-model accuracy.
                with engine.lock:
                    engine.state.clear_card('DISCUSSION_CHANGED', clock[0])
                page.wait_for_function('() => !document.querySelector("#coaching [data-guidance-message]")')
                audit['checks']['no_successor_does_not_restore_previous'] = page.locator('#coaching').inner_text()==''
                audit['checks']['history_labeled_as_history'] = page.locator('#coaching-history > summary').inner_text()=='Earlier points'
                capture('04-no-current-point')

                turn = deepcopy(engine.state.turns['t3'])
                turn['event_type'] = 'TRANSCRIPT_CORRECTED'
                turn['transcript_version'] += 1
                engine.push(turn)
                page.wait_for_function('() => document.querySelector("#coaching-history").hidden')
                audit['checks']['correction_hides_invalidated_history'] = True
                engine.controls(consent_active=False)
                assert app.view(engine.state.session_id, include_turns=True)['delivered_cards']==[]
                audit['checks']['withdrawal_clears_glance_and_history'] = app.view(
                    engine.state.session_id, include_turns=True)['guidance_glance']['display_id'] is None
                audit['display_records'] = len(engine.state.display_history)
                audit['authored_decisions'] = coach.calls
                audit['checks']['no_browser_errors'] = not audit['browser_errors']
                assert all(audit['checks'].values()), audit['checks']
                audit['status'] = 'PASS_UI_AND_LIFECYCLE_ONLY'
            finally:
                browser.close()
                server.shutdown()
                (out/'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
        service.close()
    return audit


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    result = run(args.out)
    print(json.dumps(dict(status=result['status'], checks=result['checks'], paid_requests=0)))
