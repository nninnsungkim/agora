"""Exercise both Guided pilot conditions in Edge with authored provider responses."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
import runpy
from secrets import token_hex
import sys
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import open_details

from src.ede.prepared_cards import MOON_ROUTE
from src.family.companion import CompanionPilot
from src.family.companion_fixture import PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_coaching import fixture_reasoner


fixture = runpy.run_path(str(Path(__file__).with_name('check-companion-prepared-ui.py')))


class PilotProvider(fixture['AttributionFixture']):
    supports_role_attribution = True

    def __init__(self):
        super().__init__()
        self.tasks = []

    def request(self, packet, *, task, **kwargs):
        self.tasks.append(task)
        if task == 'SPEAKER_ATTRIBUTION':
            return dict(state_version=packet['state_version'], speaker_assignments=[
                dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'], confidence='HIGH',
                     role='PARENT' if turn['speaker_id'].endswith(':0') else 'CHILD')
                for turn in packet['session_evidence'] if turn['speaker'] in ('OTHER', 'UNKNOWN', None)])
        return super().request(packet, task=task, **kwargs)


def exercise(browser, *, live):
    key = token_hex(16)
    reasoner = fixture_reasoner()
    reasoner.delivery_interval_ms = 20000
    reasoner.provider = PilotProvider()
    speech = SonioxLiveSpeech(allow_paid_api=True, key='fixture-not-a-key', audio_enabled=True,
                             connector=lambda *args, **kwargs: fixture['MoonSocket']())
    with ExitStack() as stack:
        repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        family = FamilyService(repo, PILOT_FAMILY, reasoner=reasoner, transcribe=speech,
                               family_voice=True, guided_pilot=True, prepare_sessions=True)
        stack.callback(family.close)
        seed_companion_fixture(family)
        family.companion = CompanionPilot(family, PILOT_CHILD)
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal))
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
        worker.start()
        stack.callback(worker.join, 3)
        stack.callback(server.shutdown)
        page = browser.new_page(viewport={'width': 1280, 'height': 850})
        stack.callback(page.close)
        page.goto(f'http://127.0.0.1:{server.server_port}/library?companion=1#local-key={key}')
        page.get_by_role('link', name=MOON_ROUTE['title'], exact=False).click()
        opening = page.locator('#plan-opening').inner_text()
        page.get_by_text('Ideas for the conversation', exact=True).click()
        followups = [item['move'] for item in MOON_ROUTE['prepared_investigations']]
        for move in followups:
            expect(page.locator('.agora-plan-detail').get_by_text(move,exact=True)).to_be_visible()
        page.get_by_role('button', name='Start together', exact=True).click()
        expect(page.locator('.agora-plan-detail #recording-form')).to_be_visible()
        expect(page.locator('#plan-opening')).to_have_text(opening)
        page.locator('#recording-assent').check()
        page.locator('#recording-coach').set_checked(live)
        open_details(page.locator('#recording-extras'))
        page.locator('#recording-review').check()
        expect(page.locator('#recording-knowledge-option')).to_be_hidden()
        page.locator('#start-recording').click()
        expect(page.locator('.lc-first-words .lc-opening-lead')).to_have_text(opening)
        expect(page.locator('#conversation-transcript')).not_to_have_attribute('open', '')
        expect(page.locator('#turns')).to_contain_text(fixture['CLAIM'], timeout=12000)
        expect(page.get_by_role('region', name='Live coaching workspace')).to_be_visible()
        assert family.rehearsal.parent_chat is None
        assert family.rehearsal.engine.state.workspace_lookup_enabled is False
        prepared = family.rehearsal.engine.state.session_brief['prepared_investigations']
        assert [item['move'] for item in prepared] == followups
        if live:
            expect(page.locator('#coaching .inquiry-track')).to_have_count(2)
            expect(page.locator('.inquiry-track-live .talking-point-lead')).to_have_text(
                'What would change your mind?', timeout=10000)
        else:
            expect(page.locator('#coaching .talking-point')).to_have_count(0)
        page.get_by_role('button', name='End conversation', exact=True).click()
        review = page.locator('#session-review')
        expect(review).to_be_visible()
        expect(review).to_contain_text('Ask what could make the shorter route slower.')
        review.get_by_text('From your conversation', exact=True).click()
        expect(review.locator('blockquote')).to_contain_text(fixture['CLAIM'])
        with page.expect_download() as download:
            review.get_by_role('button', name='Download session record', exact=True).click()
        export = json.loads(Path(download.value.path()).read_text(encoding='utf-8'))
        pilot = export['guided_pilot']
        assert pilot['condition'] == ('LIVE_GUIDANCE' if live else 'PREPARE_AND_REVIEW')
        assert pilot['opening_available'] and pilot['review_offered']
        assert pilot['session_review_status'] == 'READY'
        assert len(pilot['browser_rendered_ids']) == int(live)
        assert not pilot['parent_use_evidence_ids'] and not pilot['follow_up_observations']
        assert pilot['parent_use_without_evidence'] == 'UNKNOWN'
        assert export['raw_audio_included'] is False
        assert reasoner.provider.tasks.count('SESSION_REVIEW') == 1
        if not live:
            assert set(reasoner.provider.tasks) == {'SPEAKER_ATTRIBUTION', 'SESSION_REVIEW'}
        review.get_by_role('button', name='Back to questions', exact=True).click()
        expect(page.get_by_role('heading', name='Ready to explore')).to_be_visible()
        return opening, followups


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True, args=[
            '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
        ])
        try:
            assert exercise(browser, live=True) == exercise(browser, live=False)
        finally:
            browser.close()
    print('PASS: both pilot conditions used the same preparation and source-linked review. '
          'Only the live arm displayed guidance. No use inferred from display. Zero paid calls.')


if __name__ == '__main__':
    main()
