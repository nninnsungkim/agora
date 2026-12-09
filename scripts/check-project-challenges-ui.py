"""Exercise three project formats in Edge using fictional work and authored model replies."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding

from tests.test_soniox_coaching import FixtureProvider


ROOT = Path(__file__).resolve().parents[1]
family_window = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))['family_window']
CASES = [
    dict(kind='MAKE', title='Build a game someone can learn without you',
         files=('Draw a fox and two dens. Start at the fox. Roll once.',
                'Put a START arrow by the fox. Cross the stream to escape.'),
         attempts=('Dad could roll but did not know why he was moving.', 'Dad found the start arrow but went to the wrong den.'),
         feedback='An arrow can show where to start. It still needs to be clear which den is safe.',
         blocker='Our second tester can only stay for a few minutes. We have only one working round.',
         move='Keep one round. Put two different clues near the dens, then watch a new player choose.',
         ask='What could tell them which den is safe without giving away the whole game?',
         alternative='Let a new player point to where they would go before taking a single turn.',
         alt_question='What did you see on the board that made you choose that den?',
         finish='A new player can start one round and work out which den to aim for.',
         result='Aunt Jo started without a hint and picked the dry den, because of the puddle drawn by the other one.'),
    dict(kind='INVESTIGATE', title='Find out where a wet dishcloth dries fastest',
         files=('Window: blue cloth. Rack: green cloth. Window dry first.',
                'Window: green cloth. Rack: blue cloth. Window almost dry after an hour.'),
         attempts=('The blue cloth by the window felt drier first.', 'We swapped the cloths but had to stop before both were dry.'),
         feedback='Swap the cloths so we can see if it is the spot or the particular cloth.',
         blocker='We can check only once more before leaving. We cannot wait for both to dry completely.',
         move='Compare how damp the cloths feel at the same one-hour mark in each spot.',
         ask='What can we say after an hour, and what would we still need to wait to find out?',
         alternative='Keep a one-hour observation and set aside the claim about which cloth dries completely first.',
         alt_question='How would you word the recommendation so it only says what you actually saw?',
         finish='Compare the two spots at the same one-hour mark and say what remains uncertain.',
         result='At one hour the window cloth was drier both times. We did not time when either became completely dry.'),
    dict(kind='STORY', title='Write a fair-play mystery',
         files=('The bell vanished. Lia blamed the cat. It was in the wagon.',
                'The bell vanished. A wagon wheel left a muddy mark. Lia heard the cat yowl.'),
         attempts=('My reader guessed the cat and said the wagon came out of nowhere.', 'I added the muddy wheel mark before the ending.'),
         feedback='The reader noticed the wheel mark but could not tell that it was fresh.',
         blocker='There is time for one page and one reader, not the two chapters we planned.',
         move='Keep one page. Give the reader a way to tell the wagon mark is fresh before the reveal.',
         ask='What could Lia notice that tells her how recent the mark is?',
         alternative='Stop before the ending and have the reader tell you which of the two clues they trust.',
         alt_question='What would make you trust the mark more than the sound of the cat?',
         finish='One reader uses an early clue to justify the ending of a one-page mystery.',
         result='My reader chose the wagon because the tracks cut through a puddle from the new rain.'),
]


class Provider(FixtureProvider):
    def __init__(self):
        super().__init__()
        self.project_packets = []

    def request(self, packet, *, task, **options):
        assert task == 'PROJECT_DIRECTIONS', task
        case = next(case for case in CASES if case['title'] == packet['goal'])
        first, latest = packet['attempts']
        assert first['parent_feedback'][0]['text'] == case['feedback']
        assert '-'+case['files'][0] in latest['attached_text_excerpt_or_diff']
        assert '+'+case['files'][1] in latest['attached_text_excerpt_or_diff']
        blocker = packet.get('current_blocker')
        if blocker:
            assert blocker['text'] == case['blocker']
        self.project_packets.append(packet)
        return dict(options=[dict(title='Try the smallest version' if blocker else 'Test a fresh version',
            action=case['move'] if blocker else 'Repeat the test with a second person or a new trial.',
            question=case['ask'] if blocker else 'What will you watch more closely this time?',
            evidence_ids=[latest['id'], blocker['id']] if blocker else [latest['id']]),
            dict(title='Check the evidence', action=case['alternative'], question=case['alt_question'],
                evidence_ids=[first['parent_feedback'][0]['id']])])


def click(page, root, label, path):
    with page.expect_response('**/family/project/'+path) as response:
        root.get_by_role('button', name=label, exact=True).click()
    assert response.value.ok, response.value.json()
    return response.value.json()


def open_summary(root, label):
    root.locator('summary').get_by_text(label, exact=True).click()


def record(page, workspace, text, *, kind, contents=None):
    form = workspace.locator('details:has(> summary:text-is("Record a version"))')
    if form.get_attribute('open') is None:
        form.locator(':scope > summary').click()
    options = form.locator('details')
    if options.get_attribute('open') is None:
        options.locator('summary').click()
    form.get_by_label('What happened?', exact=True).select_option(kind)
    form.get_by_label('What did your child try or make?', exact=True).fill(text)
    if contents:
        form.locator('input[type=file]').set_input_files(dict(name='working-version.txt', mimeType='text/plain', buffer=contents.encode()))
    if kind == 'RESULT':
        expect(form.get_by_role('button', name='Save version')).to_be_disabled()
        form.get_by_label('We checked the result against our goal', exact=True).check()
    return click(page, form, 'Save version', 'note')


def project_from_home(page, case):
    panel = page.get_by_role('region', name='Project invitation')
    expect(panel).to_contain_text(case['title'])
    open_summary(panel, 'What makes it a challenge?')
    expect(panel).to_contain_text('Done when')
    click(page, panel, 'Take on this project', 'start')
    workspace = page.locator('#projects')
    expect(workspace.get_by_role('heading', name=case['title'])).to_be_visible()
    return workspace


def check(output):
    output.mkdir(parents=True, exist_ok=True)
    dates = datetime(2026, 10, 1, 16, tzinfo=timezone.utc)
    outcome = []
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        database = Path(directory)/'projects.db'
        for index, case in enumerate(CASES):
            day = dates + timedelta(days=index * 3)
            with patch('src.family.inquiry.now', return_value=day.isoformat()) as clock, \
                    family_window(pw, database, width=1200, provider_factory=Provider) as (page, family, provider, audio):
                family.projects.share_artifact_text = True  # The test provider has no network access.
                if index == 0:
                    finish_onboarding(page, 'Jamie', 'Robin')
                workspace = project_from_home(page, case)
                version = record(page, workspace, case['attempts'][0], kind='ATTEMPT', contents=case['files'][0])
                assert version['challenge'] == case['kind'] and version['steps'][0]['artifact']['digest']
                open_summary(workspace, 'Add feedback to this version')
                workspace.get_by_label('What did you notice? What might help next?', exact=True).fill(case['feedback'])
                clock.return_value = (day + timedelta(minutes=15)).isoformat()
                click(page, workspace, 'Save feedback', 'note')

                clock.return_value = (day + timedelta(days=1)).isoformat()
                page.reload()
                panel = page.get_by_role('region', name='Project invitation')
                expect(panel.get_by_role('button', name='Open your project')).to_be_visible()
                expect(panel.get_by_role('button', name='Take on this project')).to_have_count(0)
                panel.get_by_role('button', name='Open your project').click()
                revised = record(page, workspace, case['attempts'][1], kind='REVISION', contents=case['files'][1])
                before = click(page, workspace, 'Get help if you’re stuck', 'directions')['options']
                open_summary(workspace, 'Write down what got in the way')
                workspace.get_by_label('What’s keeping you from the next try?', exact=True).fill(case['blocker'])
                clock.return_value = (day + timedelta(days=1, minutes=10)).isoformat()
                click(page, workspace, 'Save what’s blocking you', 'note')
                expect(workspace.get_by_text(before[0]['action'], exact=True)).to_have_count(0)
                page.get_by_role('button', name='Explore', exact=True).click()
                panel.get_by_role('button', name='Pick up where you got stuck').click()
                after = click(page, workspace, 'Find a way forward', 'directions')['options']
                assert before[0]['action'] != after[0]['action'] and len(provider.project_packets) == 2
                expect(workspace.get_by_text(case['ask'], exact=True)).to_be_visible()
                page.screenshot(path=str(output/f"{case['kind'].lower()}-recovery.png"), full_page=True)
                card = workspace.locator('.agora-project-option').first
                clock.return_value = (day + timedelta(days=1, minutes=12)).isoformat()
                chosen = click(page, card, 'My child picked this', 'choose-direction')
                assert chosen['next_step'] == case['move'] and len(chosen['steps']) == 2
                open_summary(workspace, 'Adjust what counts as finished')
                workspace.get_by_label('What would a smaller finished version look like?', exact=True).fill(case['finish'])
                clock.return_value = (day + timedelta(days=1, minutes=15)).isoformat()
                updated = click(page, workspace, 'Save the new finish line', 'note')
                assert updated['finish_when'] == case['finish'] and updated['original_finish_when'] == revised['finish_when']

                clock.return_value = (day + timedelta(days=2)).isoformat()
                page.reload()
                page.get_by_role('button', name='Projects', exact=True).click()
                expect(workspace.get_by_role('heading', name=case['title'])).to_be_visible()
                with page.expect_download() as download:
                    workspace.get_by_role('button', name='Download · working-version.txt', exact=True).first.click()
                downloaded = Path(download.value.path()).read_text(encoding='utf-8')
                assert downloaded == case['files'][1], downloaded
                finished = record(page, workspace, case['result'], kind='RESULT')
                assert finished['status'] == 'COMPLETED' and 'blocker' not in finished and len(finished['steps']) == 3
                assert len({step['evidence']['occurred_at'][:10] for step in finished['steps']}) == 3
                page.get_by_role('button', name='Explore', exact=True).click()
                if index + 1 < len(CASES):
                    expect(panel).to_contain_text(CASES[index + 1]['title'])
                else:
                    expect(panel.get_by_role('button', name='Take on this project')).to_have_count(0)
                assert not audio
                outcome.append(dict(kind=case['kind'], before=before, recovery=after,
                    final=finished, downloaded_revision=downloaded))
    (output/'result.json').write_text(json.dumps(dict(mode='AUTHORED_PROJECT_DIRECTIONS', paid_requests=0,
        cases=outcome), ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    check(parser.parse_args().out)
    print('Making, investigation, and storytelling project walkthroughs passed in Edge.')
