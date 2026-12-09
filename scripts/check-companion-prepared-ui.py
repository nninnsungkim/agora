"""Measure a prepared card in Edge with injected Soniox tokens and role assignment."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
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
from tests.test_soniox_coaching import FixtureProvider, fixture_reasoner
from tests.test_soniox_live import Socket, token


CLAIM = 'The short route must be faster.'


class MoonSocket(Socket):
    def __init__(self):
        super().__init__()
        self.audio_bytes = 0

    def send(self, value):
        super().send(value)
        if isinstance(value, bytes):
            previous = self.audio_bytes
            self.audio_bytes += len(value)
            if previous < 64000 <= self.audio_bytes:
                self.messages.put(json.dumps(dict(tokens=[
                    token('Our rover can take two routes across the craters on the Moon.', '1', 0, 600, True),
                    token(' ' + CLAIM, '2', 700, 1100, True),
                    dict(text='<end>', is_final=True),
                ])))


class AttributionFixture(FixtureProvider):
    max_output_tokens = 1000

    def __init__(self):
        super().__init__()
        self.review_requests = 0

    def request(self, packet, *, task, **kwargs):
        if task == 'COACHING':
            answer = super().request(packet, task=task, **kwargs) if 'guidance_stack' in packet else self.reason(packet)
            if 'prepared_investigation_id' in kwargs['output_schema']['properties']:
                answer['prepared_investigation_id'] = None
            return answer
        if task == 'SESSION_REVIEW':
            self.review_requests += 1
            return dict(state_version=packet['state_version'], keep_doing=None, revisit=None,
                        try_next_time=dict(message="Ask what could make the shorter route slower.",
                                           evidence_turn_ids=[packet['transcript'][-1]['turn_id']]))
        return super().request(packet, task=task, **kwargs)


def main():
    key = token_hex(16)
    with ExitStack() as stack:
        family_repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        adult_repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        reasoner = fixture_reasoner()
        reasoner.delivery_interval_ms = 20000
        reasoner.provider = AttributionFixture()
        speech = SonioxLiveSpeech(allow_paid_api=True, key='fixture-not-a-key',
                                  audio_enabled=True, connector=lambda *args, **kwargs: MoonSocket())
        family = FamilyService(family_repo, PILOT_FAMILY)
        stack.callback(family.close)
        adult = FamilyService(adult_repo, 'isolated-prepared-ui', reasoner=reasoner,
                              transcribe=speech, recording_test=True)
        stack.callback(adult.close)
        seed_companion_fixture(family)
        family.companion = CompanionPilot(family, PILOT_CHILD, recording=adult.rehearsal)
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal,
                                                   recording=adult.rehearsal))
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel='msedge', args=[
                    '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
                ])
                page = browser.new_page(viewport={'width': 1120, 'height': 780})
                page.goto(base + '/library?companion=1#local-key=' + key)
                page.get_by_role('link', name=MOON_ROUTE['title'], exact=False).click()
                page.get_by_role('button', name='Start together', exact=True).click()
                expect(page.locator('#plan-title:visible, #companion-recording-title:visible')).to_have_text(MOON_ROUTE['title'])
                page.get_by_text('Possible follow-ups', exact=True).click()
                for option in MOON_ROUTE['prepared_investigations']:
                    expect(page.locator('#companion-recording-guide').get_by_text(option['move'], exact=True)).to_be_visible()
                page.locator('#recording-assent').check()
                page.locator('#recording-coach').check()
                open_details(page.locator('#recording-extras'))
                page.locator('#recording-review').check()
                with page.expect_response('**/guidance/rendered') as acknowledged:
                    page.locator('#start-recording').click()
                    expect(page.locator('#turns')).to_contain_text(CLAIM, timeout=10000)
                assert acknowledged.value.ok
                move = MOON_ROUTE['prepared_investigations'][0]['move']
                expect(page.locator('#coaching')).to_contain_text(move, timeout=5000)
                expect(page.locator('#coaching')).to_contain_text('From the session plan')
                expect(page.locator('#coach-diagnostics')).to_be_hidden()
                state = adult.rehearsal.engine.state
                card, = state.display_history
                assert card['prepared_investigation_id'] == 'moon-route-speed'
                assert card['delivery_status'] == 'RENDER_CONFIRMED'
                roles = [[turn['speaker'] for turn in snapshot['session_evidence']]
                         for snapshot in reasoner.provider.snapshots]
                assert len(roles) == 1 and roles[0] == ['OTHER', 'OTHER'], roles
                timing = card['delivery_timing']['final_to_display_ms']
                page.get_by_role('button', name='End conversation', exact=True).click()
                review = page.locator('#session-review')
                expect(review).to_be_visible()
                assert reasoner.provider.review_requests == 0
                review.get_by_role('button', name='See how it went', exact=True).click()
                expect(review).to_contain_text('Ask what could make the shorter route slower.')
                review.get_by_text('From your conversation', exact=True).click()
                quote = review.locator('blockquote')
                expect(quote).to_be_visible()
                expect(quote).to_contain_text(CLAIM)
                assert reasoner.provider.review_requests == 1
                with page.expect_download() as pending:
                    review.get_by_role('button', name='Download session record').click()
                export = json.loads(Path(pending.value.path()).read_text(encoding='utf-8'))
                assert export['raw_audio_included'] is False
                assert isinstance(export['browser_transcription_measurements'], list)
                assert export['coaching']['displays'][0]['display_id'] == card['display_id']
                review.get_by_role('button', name='Back to questions', exact=True).click()
                expect(page.get_by_role('heading', name='Ready to explore')).to_be_visible()
                assert adult.rehearsal.finished_recording is None
                browser.close()
        finally:
            server.shutdown()
            thread.join(timeout=3)
    print(f'Prepared card painted and acknowledged in Edge: {timing} ms from the injected final transcript.')
    print('One fixture call for role assignment, zero calls for card selection, zero paid API calls.')
    print('Finished-session review, evidence, export and return passed.')


if __name__ == '__main__':
    main()
