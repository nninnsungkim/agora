"""Verify three separate project days and the optional project-to-coach handoff in Edge."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import runpy
from sqlite3 import connect
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from tests.test_soniox_coaching import FixtureProvider
from tests.ui_onboarding import finish_onboarding


family_window = runpy.run_path(str(Path(__file__).with_name('check-korean-pilot-ui.py')))['family_window']
GOAL = 'Make a board game where the player behind still has a chance'
FINISH = 'Play once from each position and explain why each route is worth choosing.'
FIRST = 'After Dad got three spaces ahead, I never caught him.'
SHORTCUT = 'Add a shortcut, but make it fail if you roll a one.'
SECOND = 'We both kept taking the shortcut. Rolling a one hardly ever stopped us.'
RISKIER = 'Make the shortcut fail on a one, two, or three and swap who starts ahead.'
THIRD = 'Dad took the long route when he was ahead. I tried the shortcut and still jumped past him.'
PARENT = "Let's swap pieces this time. You can start in front."
CHILD = "If I'm in front I'd still take the long way. I only need two more spaces."
CARD = 'Put the leader one space from the finish. Would the player behind still have a reason to try the shortcut?'


class Provider(FixtureProvider):
    supports_role_attribution = True

    def __init__(self):
        super().__init__()
        self.help_packets = []

    def request(self, packet, *, task, **options):
        if task == 'SPEAKER_ATTRIBUTION':
            response = dict(state_version=packet['state_version'], speaker_assignments=[
                dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'],
                     role='PARENT' if turn['text'] == PARENT else 'CHILD', confidence='HIGH')
                for turn in packet['session_evidence']])
            if 'opening_question' in options['output_schema']['properties']:
                response['opening_question'] = None
            return response
        if task == 'PROJECT_DIRECTIONS':
            self.help_packets.append(packet)
            last = packet['attempts'][-1]
            return dict(options=[
                dict(title='Try a bigger risk', action='Pick more rolls that block the shortcut and play again.',
                     question='How often should the shortcut fail?', evidence_ids=[last['id']]),
                dict(title='Change the reward', action='Make the shortcut save one space and see who takes it.',
                     question='How much of a lead would make the shortcut worth it?', evidence_ids=[last['id']]),
            ])
        return super().request(packet, task=task, **options)

    def reason(self, packet):
        result = super().reason(packet)
        if result['guidance']:
            result['guidance']['message'] = CARD
        return result


def submit(page, scope, button, route):
    with page.expect_response('**/family/project/' + route) as response:
        scope.get_by_role('button', name=button, exact=True).click()
    assert response.value.ok, response.value.text()
    return response.value.json()


def open_project(page):
    page.get_by_role('button', name='Projects', exact=True).click()
    workspace = page.locator('#projects')
    expect(workspace.get_by_role('heading', name=GOAL, exact=True)).to_be_visible()
    return workspace


def check_resume(workspace, last, next_try, *, reopened=True):
    resume = workspace.get_by_role('region', name='Pick up where you left off')
    last_line = expect(resume.get_by_text(last, exact=True))
    if reopened:
        last_line.to_be_in_viewport()
    else:
        last_line.to_be_visible()
    if next_try:
        expect(resume.get_by_text(next_try, exact=True)).to_be_in_viewport()
    else:
        expect(resume.get_by_role('heading', name='Next try your child picked')).to_have_count(0)


def record(page, workspace, date, text, next_try=None, *, finish=False):
    form = workspace.locator('details:has(> summary:text-is("Record a version"))')
    if form.get_attribute('open') is None:
        form.locator(':scope > summary').click()
    form.get_by_label('What did your child try or make?', exact=True).fill(text)
    if next_try:
        form.get_by_label('What does your child want to try next?', exact=True).fill(next_try)
    if finish:
        form.get_by_text('Options for this try', exact=True).click()
        form.get_by_label('What happened?', exact=True).select_option('RESULT')
        form.get_by_label('We checked the result against our goal', exact=True).check()
    with patch('src.family.inquiry.now', return_value=f'{date}T17:00:00+00:00'):
        return submit(page, form, 'Save version', 'note')


def walk(out):
    out.mkdir(parents=True, exist_ok=True)
    config = dict(provider_factory=Provider, parent_words=PARENT, child_words=CHILD)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        path = Path(directory) / 'board-game.sqlite3'
        with family_window(pw, path, **config) as (page, family, provider, audio):
            finish_onboarding(page, 'Jamie', 'Robin')
            page.get_by_role('button', name='Projects', exact=True).click()
            workspace = page.locator('#projects')
            workspace.get_by_text('New project', exact=True).click()
            workspace.get_by_label('What do you want to make or find out?', exact=True).fill(GOAL)
            workspace.get_by_label('How will you know it is finished?', exact=True).fill(FINISH)
            created = submit(page, workspace, 'Start this project', 'start')
            saved = record(page, workspace, '2026-11-24', FIRST, SHORTCUT)
            assert saved['id'] == created['id'] and saved['next_step'] == SHORTCUT
            assert not provider.help_packets and not audio and family.rehearsal.engine is None

        with family_window(pw, path, **config) as (page, family, provider, audio):
            workspace = open_project(page)
            check_resume(workspace, FIRST, SHORTCUT)
            assert not provider.help_packets
            saved = record(page, workspace, '2026-11-25', SECOND)
            assert saved['next_step'] is None and not provider.help_packets
            submit(page, workspace, 'Get help if you’re stuck', 'directions')
            assert len(provider.help_packets) == 1
            assert provider.help_packets[0]['attempts'][-1]['text'] == SECOND
            check_resume(workspace, SECOND, None, reopened=False)
            workspace.get_by_text('Write down your child’s idea', exact=True).click()
            workspace.get_by_label('What do they want to try?', exact=True).fill(RISKIER)
            picked = submit(page, workspace, 'Save their choice', 'choose-direction')
            assert picked['next_step'] == RISKIER and len(picked['steps']) == 2
            assert not audio and family.rehearsal.engine is None

        with family_window(pw, path, **config) as (page, family, provider, audio):
            workspace = open_project(page)
            check_resume(workspace, SECOND, RISKIER)
            page.screenshot(path=str(out / 'day-3-reopen.png'))
            # A separate copy lets the three-day project finish entirely without audio.
            finished = path.with_name('with-live.sqlite3')
            with closing(connect(path)) as source, closing(connect(finished)) as destination:
                source.backup(destination)
            done = record(page, workspace, '2026-11-26', THIRD, finish=True)
            check_resume(workspace, THIRD, None, reopened=False)
            assert done['status'] == 'COMPLETED' and len(done['steps']) == 3
            assert [step['evidence']['occurred_at'][:10] for step in done['steps']] == [
                '2026-11-24', '2026-11-25', '2026-11-26']
            assert not audio and not provider.help_packets and family.rehearsal.engine is None
            page.screenshot(path=str(out / 'finished.png'))

        with family_window(pw, finished, **config) as (page, family, provider, audio):
            workspace = open_project(page)
            talk = workspace.get_by_role('button', name='Talk with live coaching', exact=True)
            talk.click()
            expect(page.locator('#companion-recording-title')).to_have_text(GOAL)
            expect(page.locator('#recording-coach')).not_to_be_checked()
            assert not audio and family.rehearsal.engine is None
            page.get_by_role('button', name='Back to project', exact=True).click()
            check_resume(workspace, SECOND, RISKIER)
            talk.click()
            page.locator('#recording-assent').check()
            page.locator('#recording-coach').check()
            page.locator('#start-recording').click()
            expect(page.locator('#turns')).to_contain_text(CHILD, timeout=20000)
            expect(page.locator('#coaching')).to_contain_text(CARD, timeout=22000)
            expect(page.get_by_text(CARD, exact=True).first).to_be_visible()
            expect(page.locator('#live-project')).to_be_hidden()
            state = family.rehearsal.engine.state
            saved_session = family.repo.session(family.family_id, state.session_id)
            assert saved_session['project_id'] == created['id'] and saved_session['child_id'] == created['child_id']
            assert 'project_context' not in saved_session['checkpoint']
            sent = next(packet['project_context'] for packet in provider.snapshots if packet.get('project_context'))
            assert sent == dict(goal=GOAL, finish_when=FINISH, child_selected_next_try=RISKIER,
                                last_attempt=dict(text=SECOND, basis='PARENT_RECORD'))
            assert audio and not provider.help_packets
            page.screenshot(path=str(out / 'project-live.png'))
            page.locator('#end').click()
            expect(workspace.get_by_role('heading', name=GOAL, exact=True)).to_be_visible()
            check_resume(workspace, SECOND, RISKIER)
            assert family.rehearsal.phase != 'live'

    (out / 'result.json').write_text(json.dumps(dict(days=3, board_game=done, no_recording_streams=0,
        requested_help_fixture_calls=1, live_project_context=sent, live_fixture_card=CARD, paid_requests=0),
        ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    walk(parser.parse_args().out)
    print('Three project days and project-to-coach handoff passed in Edge.')
