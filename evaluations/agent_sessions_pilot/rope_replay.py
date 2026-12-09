"""Edge delivery check with 15 unchanged, published father–daughter turns.

Provider replies are fixed test inputs. The source has no measured times.
"""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from threading import Thread
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from evaluations.coaching_loop.stack_screen import StackFixture
from src.coaching_cadence import CoachingCadence
from src.coaching_jobs import CoachingJobs
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from tests.test_guided_events import event


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'evaluations/coaching_loop/development_sources/black-box-parent-daughter.json'
OPEN_QUESTION = 'Which ends are joined inside the box?'
OTHER_QUESTION = 'What would you have to pull to tell a knot from a loop?'


class ControlledJobs(CoachingJobs):
    # Exercise browser admission and ACK while the fixture sets judgment times.
    def pump(self, now_ms):
        pass


def run(out):
    from playwright.sync_api import expect, sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    protocol = json.loads(SOURCE.read_text(encoding='utf-8'))
    supplied = protocol['source_turns']
    evidence = dict(
        provenance=protocol['source'], rights=protocol['rights'],
        source_sha256=sha256(SOURCE.read_bytes()).hexdigest(),
        model_responses='AUTHORED_FIXTURE', paid_calls=0, audio=False,
        timing=protocol['timing_estimate'], frames=[])
    clock = [0]
    coach = StackFixture()

    with closing(Repository('sqlite:///:memory:', initialize=True)) as repo, sync_playwright() as p:
        with closing(FamilyService(repo, 'published-rope', reasoner=coach)) as family:
            family.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child'))
            app = family.rehearsal
            key = uuid4().hex
            with create_server('127.0.0.1', 0, key, app) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    with closing(p.chromium.launch(channel='msedge', headless=True)) as browser:
                        page = browser.new_page(viewport=dict(width=1280, height=800))
                        page.goto(f'http://127.0.0.1:{server.server_port}/library#local-key={key}')
                        page.get_by_role('button', name='Start a conversation', exact=True).click()
                        page.locator('#topic').fill(protocol['topic'])
                        with patch('src.iphone_experiment.CoachingJobs', ControlledJobs):
                            page.get_by_role('button', name='Start text conversation', exact=True).click()
                            expect(page.locator('#live')).to_be_visible()
                        engine = app.engine
                        app.now = lambda: clock[0]
                        engine.session_clock = app.now
                        session_id = engine.state.session_id
                        cadence = CoachingCadence(opportunity_led=True)
                        cards = page.locator('#coaching .talking-point-lead')
                        question = page.locator('.lc-open-question')
                        original_card = None
                        retained_card = None

                        def frame(name):
                            page.screenshot(path=str(out / f'{name}.png'))
                            evidence['frames'].append(dict(name=name, checkpoint_ms=clock[0],
                                screenshot=f'{name}.png', cards=cards.all_text_contents(),
                                open_question=question.all_text_contents(), session_phase=app.phase))

                        def commit(message=None, note=None, edits=()):
                            coach.message = message
                            coach.inquiry_update = note
                            coach.stack_updates = list(edits)
                            snap = engine.state.snapshot(clock[0])
                            cadence.observe(snap['latest_turn'], snap['controls'], clock[0])
                            snap['delivery_policy'] = cadence.policy()
                            candidate = engine.prepare_snapshot(snap)
                            decision = engine.commit(candidate, clock[0])
                            if note and not engine.state.interaction_context:
                                raise AssertionError((candidate['inquiry_update'], bool(candidate['reference_basis']),
                                                      snap['state_version'], decision['reason_codes']))
                            return decision

                        def await_card(decision, wording):
                            assert decision['issued'], decision
                            expect(cards.filter(has_text=wording)).to_be_visible()
                            display_id = decision['display_id']
                            deadline = monotonic() + 4
                            while monotonic() < deadline:
                                if any(row.get('rendered_by') == 'BROWSER' and row['display_id'] == display_id
                                       for row in engine.state.display_history):
                                    break
                                page.wait_for_timeout(25)
                            else:
                                raise AssertionError(f'No Edge render acknowledgment: {display_id}')
                            return display_id

                        for line in supplied:
                            number = line['original_turn_number']
                            tid = f't{number}'
                            role = protocol['role_mapping'][line['role']]
                            clock[0] = line['end_ms']
                            app.ingest(session_id, event(session_id, event_id=tid, turn_id=tid,
                                event_type='TRANSCRIPT_FINAL', speaker=role,
                                speaker_id=role.lower(), role_source='MANUAL_INPUT',
                                start_ms=line['start_ms'], end_ms=line['end_ms'], text=line['text'],
                                speaker_confidence=1), include_diagnostics=False)
                            if number == 7:
                                note = dict(open_question=dict(question=OPEN_QUESTION, evidence_turn_ids=[tid]),
                                            child_idea_turn_ids=[tid], parent_contribution_turn_ids=['t6'])
                                original_card = await_card(commit(OPEN_QUESTION, note), OPEN_QUESTION)
                            if number == 8:
                                retained_card = await_card(commit(OTHER_QUESTION), OTHER_QUESTION)
                            if number == 11:
                                expect(question).to_contain_text(OPEN_QUESTION)
                                expect(cards).to_have_count(2)
                                frame('before-child-answer')
                            if number == 12:
                                outcome = commit(edits=[dict(display_id=original_card, action='ADDRESSED',
                                                            evidence_turn_ids=[tid])])
                                assert outcome['decision'] == 'WAIT', outcome
                                expect(cards).to_have_text([OTHER_QUESTION])
                                page.wait_for_timeout(250)
                                frame('after-child-answer-no-successor')
                            if number == 15:
                                frame('after-father-tests')

                        actual = [engine.state.turns[f't{i}']['text'] for i in range(1, len(supplied) + 1)]
                        assert actual == [line['text'] for line in supplied]
                        assert len(engine.state.display_history) == 2
                        active, = app.view(session_id, include_turns=True,
                                          include_diagnostics=False)['guidance_stack']
                        assert active['display_id'] == retained_card
                        evidence['checks'] = dict(
                            exact_source_turns=len(actual), display_receipts=len(engine.state.display_history),
                            answered_point_removed_without_successor=True, unrelated_point_retained=True,
                            open_question_cleared=not any(frame['open_question'] for frame in evidence['frames'][1:]),
                            session_remained_live=app.phase == 'live')
                finally:
                    server.shutdown()
                    thread.join(4)
    (out / 'rope.json').write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding='utf-8')
    return evidence['checks']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.out), ensure_ascii=False))
